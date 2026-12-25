"""Exercise the real nginx configuration with two successive PHP-FPM addresses."""
import subprocess
import tempfile
import time
import uuid
from contextlib import ExitStack
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def docker(*args, check=True):
    return subprocess.run(
        ["docker", *args], check=check, text=True, stdout=subprocess.PIPE, timeout=120,
    ).stdout.strip()


def wait_for(web, expected):
    for _ in range(20):
        body = docker("exec", web, "wget", "-T", "2", "-qO-",
                      "http://127.0.0.1/status.php", check=False)
        if body == expected:
            print(f"FastCGI responded from {expected}")
            return
        time.sleep(1)
    raise RuntimeError(f"No response from {expected}")


def main():
    with ExitStack() as cleanup:
        root = Path(cleanup.enter_context(tempfile.TemporaryDirectory()))
        script = root / "status.php"
        script.write_text("<?php echo gethostname();", encoding="ascii")
        script.chmod(0o644)
        network = docker("network", "create", "--internal", f"fpm-test-{uuid.uuid4().hex}")
        cleanup.callback(docker, "network", "rm", network)

        def start(role, image, *args):
            cid = docker("run", "-d", "--network", network, "--hostname", role,
                         "--mount", f"type=bind,src={script},dst=/var/www/html/status.php,readonly",
                         *args, image)
            cleanup.callback(docker, "rm", "-fv", cid)
            return cid

        def app(name):
            return start(name, "php:8.4-fpm-alpine", "--network-alias", "app")

        def address(cid):
            return docker("inspect", "-f", "{{range .NetworkSettings.Networks}}{{.IPAddress}}{{end}}", cid)

        first = app("before")
        conf = ROOT / ".docker/nginx/nginx.conf"
        web = start("web", "nginx:stable-alpine-slim", "--mount",
                    f"type=bind,src={conf},dst=/etc/nginx/nginx.conf,readonly")
        docker("exec", web, "nginx", "-t")
        wait_for(web, "before")
        # Keep the old IP allocated until the replacement has its own IP.
        second = app("after")
        if not address(second) or address(first) == address(second):
            raise RuntimeError("Expected a different IP for the new FPM instance")
        docker("network", "disconnect", network, first)
        wait_for(web, "after")
        if docker("inspect", "-f", "{{.RestartCount}}", web) != "0":
            raise RuntimeError("nginx restarted")


if __name__ == "__main__":
    main()
