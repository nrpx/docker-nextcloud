"""Run the rendered shell probes offline with controlled dependency responses."""
import json
import os
import re
import subprocess

services = json.loads(subprocess.check_output([
    "docker", "compose", "-f", "docker-compose.yml", "config", "--format", "json",
]))["services"]


def probe(service):
    return services[service]["healthcheck"]["test"][1].replace("$$", "$")


def check(service, stub, body, expected, *, rc=0):
    proc = subprocess.run(
        ["sh", "-c", stub + "\n" + probe(service)],
        env={**os.environ, "BODY": body, "RC": str(rc)}, timeout=5,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE,
    )
    if (proc.returncode == 0) != expected:
        raise AssertionError((service, body, expected, proc.returncode))


# The database may start before the application has created any tables.
sql = probe("db")
assert "pg_is_in_recovery()" in sql and "transaction_read_only" in sql
assert not re.search(r"\b(?:from|join)\b", sql, flags=re.IGNORECASE)
db = """
cat() { echo fixture; }
psql() { printf '%s' "$BODY"; return "$RC"; }
"""
check("db", db, "t", True)
check("db", db, "f", False)
check("db", db, "", False)
check("db", db, "t", False, rc=2)

web = """wget() { printf '%s' "$BODY"; return "$RC"; }"""
ready = dict(installed=True, maintenance=False, needsDbUpgrade=False)
check("web", web, json.dumps(ready, separators=(",", ":")), True)
check("web", web, json.dumps(ready), True)
for key, value in ready.items():
    check("web", web, json.dumps({**ready, key: not value}), False)
    check("web", web, json.dumps({k: v for k, v in ready.items() if k != key}), False)
check("web", web, json.dumps(ready), False, rc=1)
check("web", web, "<html>not available</html>", False)

cron = """
grep() { return 0; }
su() { printf '%s' "$BODY"; return "$RC"; }
date() { echo 2000; }
"""
assert "occ config:app:get core lastcron" in probe("cron")
check("cron", cron, "1900", True)
check("cron", cron, "1100", False)
check("cron", cron, "2001", False)
check("cron", cron, "", False)
check("cron", cron, "1900", False, rc=1)
