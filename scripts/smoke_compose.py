"""Start the built image through docker-compose.yml with its production restrictions.

Run as `python -m scripts.smoke_compose --image <image>`. No secrets or network are used.
"""

import argparse
import json
import os
import tempfile
import time
from pathlib import Path

from scripts.smoke_container import docker

COMPOSE_FILE = Path(__file__).resolve().parents[1] / "docker-compose.yml"
NAME = "media-alerts-smoke"
# Far below stop_grace_period, so a container that ignores SIGTERM fails.
STOP_SECONDS = 30
OVERRIDE = {
    "services": {
        "digest": {
            # The production name would collide with a digest already on this host.
            "container_name": NAME,
            # A crash must stay visible instead of restarting until the timeout.
            "restart": "no",
            "network_mode": "none",
            "environment": {"RUN_ON_START": "0"},
        }
    }
}
# Arguments: writable directories, "--", then paths that must be on a read-only mount.
WRITE_CHECK = """
import os, sys, tempfile

split = sys.argv.index("--")
for folder in sys.argv[1:split]:
    with tempfile.NamedTemporaryFile(dir=folder):
        pass
for path in sys.argv[split + 1:]:
    if not os.statvfs(path).f_flag & os.ST_RDONLY:
        sys.exit(f"Not mounted read-only: {path}")
"""


def inspect(container):
    return json.loads(docker("inspect", container, capture=True).stdout)[0]


def check_restrictions(info, image, data):
    """Compare what Docker applied with what docker-compose.yml asks for."""
    assert info["Config"]["Image"] == image, f"Wrong image: {info['Config']['Image']}"
    assert info["Config"]["User"] == f"{os.getuid()}:{os.getgid()}", "Wrong user"
    sources = [m["Source"] for m in info["Mounts"] if m["Destination"] == "/app/data"]
    assert sources == [str(data)], f"Wrong data mount: {sources}"
    host = info["HostConfig"]
    expected = {
        "ReadonlyRootfs": True,
        "CapDrop": ["ALL"],
        "CapAdd": None,
        "SecurityOpt": ["no-new-privileges:true"],
        "Init": True,
        "NetworkMode": "none",
    }
    for setting, value in expected.items():
        assert host.get(setting) == value, f"{setting} is {host.get(setting)!r}"
    assert "/tmp" in (host.get("Tmpfs") or {}), f"Tmpfs is {host.get('Tmpfs')!r}"


def wait_until_sleeping(container):
    deadline = time.monotonic() + 120
    while time.monotonic() < deadline:
        assert inspect(container)["State"]["Running"], "Service exited"
        if "Sleeping" in docker("logs", container, capture=True).stderr:
            return
        time.sleep(1)
    raise RuntimeError("Service did not become ready")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--image", required=True)
    image = parser.parse_args().image
    os.environ.update(
        IMAGE_TAG=image.rsplit(":", 1)[1], APP_UID=str(os.getuid()), APP_GID=str(os.getgid())
    )

    with tempfile.TemporaryDirectory() as folder:
        # As the project directory, it is where ./data and .env are looked up, so
        # neither the checkout's data nor anyone's real .env reaches the container.
        project = Path(folder).resolve()
        data = project / "data"
        data.mkdir()
        override = project / "override.json"
        override.write_text(json.dumps(OVERRIDE))
        compose = [
            "compose",
            "--project-name",
            NAME,
            "--project-directory",
            str(project),
            "-f",
            str(COMPOSE_FILE),
            "-f",
            str(override),
        ]
        try:
            # Never pull: a published image must not stand in for the one just built.
            docker(*compose, "up", "--detach", "--no-build", "--pull", "never")
            container = docker(*compose, "ps", "--all", "--quiet", capture=True).stdout.strip()
            check_restrictions(inspect(container), image, data)
            wait_until_sleeping(container)
            check = ["python", "-c", WRITE_CHECK, "/app/data", "/tmp", "--", "/", "/app/src"]
            docker("exec", container, *check)
            docker("exec", container, "python", "-m", "src.healthcheck")

            started = time.monotonic()
            docker(*compose, "stop")
            elapsed = time.monotonic() - started
            assert elapsed < STOP_SECONDS, f"Stop took {elapsed:.0f}s"
            code = inspect(container)["State"]["ExitCode"]
            assert code == 0, f"Exited with {code} on stop"
        finally:
            try:
                docker(*compose, "logs", "--no-color")
            finally:
                docker(*compose, "down", "--volumes", "--timeout", "10")


if __name__ == "__main__":
    main()
