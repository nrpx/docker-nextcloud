"""Exercise the real nginx configuration with two successive PHP-FPM addresses."""
import json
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
    config = json.loads(docker("compose", "-f", str(ROOT / "docker-compose.yml"),
                               "config", "--format", "json"))
    probe = config["services"]["app"]["healthcheck"]
    assert probe["test"] == ["CMD-SHELL", "exec /bin/busybox nc -z -w 3 127.0.0.1 9000"]
    assert probe["interval"] == "30s" and probe["retries"] == 4
    command = probe["test"][1]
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
        docker("exec", first, "sh", "-c", command)
        closed = command.removesuffix("9000") + "1"
        refused = subprocess.run(["docker", "exec", first, "sh", "-c", closed], timeout=10)
        assert refused.returncode == 1, "Expected connection refusal on loopback port 1"
        # Keep the old IP allocated until the replacement has its own IP.
        second = app("after")
        if not address(second) or address(first) == address(second):
            raise RuntimeError("Expected a different IP for the new FPM instance")
        docker("network", "disconnect", network, first)
        wait_for(web, "after")
        docker("exec", second, "sh", "-c", command)
        if docker("inspect", "-f", "{{.RestartCount}}", web) != "0":
            raise RuntimeError("nginx restarted")


if __name__ == "__main__":
    main()
