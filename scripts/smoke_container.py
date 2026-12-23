"""Verify a production container without credentials or upstream services."""

import argparse
import json
import subprocess
import time

# Runs inside the container as its default user. One script, so an unrelated
# `docker exec` error cannot pass for "not writable".
WRITE_CHECK = """
import os, sys, tempfile

data, *protected = sys.argv[1:]
with tempfile.NamedTemporaryFile(dir=data):
    pass
for root in protected:
    if not os.path.isdir(root):
        sys.exit(f"Missing: {root}")
    for folder, _, files in os.walk(root):
        for path in [folder, *(os.path.join(folder, name) for name in files)]:
            if os.access(path, os.W_OK):
                sys.exit(f"Writable by the app user: {path}")
"""


def docker(*args, capture=False):
    """Run Docker and surface failures to CI."""
    return subprocess.run(
        ["docker", *args], check=True, text=True, capture_output=capture, timeout=180
    )


def main():
    """Check the default command, non-root user, readiness, and file permissions."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--image", required=True)
    args = parser.parse_args()
    container = docker(
        "run", "--detach", "--network", "none", "--env", "RUN_ON_START=0", args.image, capture=True
    ).stdout.strip()
    try:
        deadline = time.monotonic() + 120
        while time.monotonic() < deadline:
            info = json.loads(docker("inspect", container, capture=True).stdout)[0]
            assert info["Config"]["User"] not in ("", "root", "0"), "Container must run non-root"
            assert info["State"]["Running"], "Default command exited"
            if "Sleeping" in docker("logs", container, capture=True).stderr:
                docker("exec", container, "python", "-m", "src", "--help")
                check = ["python", "-c", WRITE_CHECK, "/app/data", "/app/src", "/opt/venv"]
                docker("exec", container, *check)
                return
            time.sleep(1)
        raise RuntimeError("Container did not become ready")
    finally:
        try:
            docker("logs", container)
        finally:
            docker("rm", "--force", container)


if __name__ == "__main__":
    main()
