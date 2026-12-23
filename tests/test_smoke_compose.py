"""Offline Compose smoke-script tests; Docker is always faked."""

import json
import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from scripts import smoke_compose, smoke_container

IMAGE = "ghcr.io/rummerlab/media-alerts:smoke-amd64"
HOST_CONFIG = {
    "ReadonlyRootfs": True,
    "CapDrop": ["ALL"],
    "CapAdd": None,
    "SecurityOpt": ["no-new-privileges:true"],
    "Init": True,
    "Tmpfs": {"/tmp": ""},
    "NetworkMode": "none",
}


class FakeDocker:
    """Record docker commands and answer them like a one-service Compose project."""

    def __init__(self, logs="Sleeping", exit_code=0, fail=None, image=IMAGE, mount=None, **host):
        self.calls = []
        self.logs = logs
        self.exit_code = exit_code
        self.fail = fail
        self.image = image
        self.mount = mount
        self.host = HOST_CONFIG | host
        self.running = True
        self.data = None
        self.override = None
        self.env = None
        self.clock = 0
        self.stop_seconds = 1

    def __call__(self, command, **kwargs):
        args = list(command[1:])
        self.calls.append(args)
        if args[0] == "compose" and "up" in args:
            project = Path(args[args.index("--project-directory") + 1])
            self.data = str(project / "data")
            assert Path(self.data).is_dir()
            files = [args[i + 1] for i, arg in enumerate(args) if arg == "-f"]
            self.override = json.loads(Path(files[-1]).read_text())
            self.env = dict(os.environ)
        if self.fail and self.fail(args):
            raise subprocess.CalledProcessError(1, command)
        stdout = ""
        if args[0] == "compose" and "ps" in args:
            stdout = "abc123\n"
        elif args[0] == "compose" and "stop" in args:
            self.clock += self.stop_seconds
            self.running = False
        elif args[0] == "inspect":
            info = {
                "Config": {"Image": self.image, "User": f"{os.getuid()}:{os.getgid()}"},
                "State": {"Running": self.running, "ExitCode": self.exit_code},
                "HostConfig": self.host,
                "Mounts": [{"Destination": "/app/data", "Source": self.mount or self.data}],
            }
            stdout = json.dumps([info])
        return SimpleNamespace(stdout=stdout, stderr=self.logs)

    def compose(self, command):
        return [args for args in self.calls if args[0] == "compose" and command in args]


def smoke(monkeypatch, fake):
    def monotonic():
        fake.clock += 1
        return fake.clock

    monkeypatch.setattr(smoke_container.subprocess, "run", fake)
    monkeypatch.setattr(smoke_compose.time, "monotonic", monotonic)
    monkeypatch.setattr(smoke_compose.time, "sleep", lambda _: None)
    monkeypatch.setattr(os, "environ", dict(os.environ))
    monkeypatch.setattr(sys, "argv", ["smoke_compose.py", "--image", IMAGE])
    smoke_compose.main()


def cleaned_up(fake):
    last = fake.calls[-1]
    return "down" in last and "--volumes" in last and fake.compose("logs")


def test_starts_the_built_image_through_compose_and_stops_it(monkeypatch):
    fake = FakeDocker()
    smoke(monkeypatch, fake)
    (up,) = fake.compose("up")
    assert up[up.index("--pull") + 1] == "never"
    assert up[up.index("--project-name") + 1] == "media-alerts-smoke"
    assert str(smoke_compose.COMPOSE_FILE) in up
    assert fake.env["IMAGE_TAG"] == "smoke-amd64"
    assert fake.env["APP_UID"] == str(os.getuid())
    assert fake.env["APP_GID"] == str(os.getgid())
    service = fake.override["services"]["digest"]
    assert service["network_mode"] == "none"
    assert service["environment"] == {"RUN_ON_START": "0"}
    assert any(args[0] == "exec" for args in fake.calls)
    assert fake.compose("stop")
    assert cleaned_up(fake)


def test_compose_file_exists():
    assert smoke_compose.COMPOSE_FILE.is_file()


@pytest.mark.parametrize(
    "setting, value",
    [
        ("ReadonlyRootfs", False),
        ("CapDrop", None),
        ("CapAdd", ["NET_ADMIN"]),
        ("SecurityOpt", None),
        ("Init", None),
        ("Tmpfs", None),
        ("NetworkMode", "bridge"),
    ],
)
def test_missing_restriction_fails(monkeypatch, setting, value):
    fake = FakeDocker(**{setting: value})
    with pytest.raises(AssertionError, match=setting):
        smoke(monkeypatch, fake)
    assert cleaned_up(fake)


def test_other_image_fails(monkeypatch):
    fake = FakeDocker(image="ghcr.io/rummerlab/media-alerts:latest")
    with pytest.raises(AssertionError, match="image"):
        smoke(monkeypatch, fake)
    assert cleaned_up(fake)


def test_other_data_mount_fails(monkeypatch):
    fake = FakeDocker(mount="/srv/data")
    with pytest.raises(AssertionError, match="data"):
        smoke(monkeypatch, fake)
    assert cleaned_up(fake)


def test_container_that_never_sleeps_times_out(monkeypatch):
    fake = FakeDocker(logs="starting")
    with pytest.raises(RuntimeError, match="ready"):
        smoke(monkeypatch, fake)
    assert cleaned_up(fake)


@pytest.mark.parametrize("command", ["up", "exec", "stop", "logs"])
def test_failing_command_still_cleans_up(monkeypatch, command):
    fake = FakeDocker(fail=lambda args: command in args)
    with pytest.raises(subprocess.CalledProcessError):
        smoke(monkeypatch, fake)
    assert cleaned_up(fake)


def test_slow_stop_fails(monkeypatch):
    fake = FakeDocker()
    fake.stop_seconds = 120
    with pytest.raises(AssertionError, match="Stop took"):
        smoke(monkeypatch, fake)
    assert cleaned_up(fake)


def test_killed_container_fails(monkeypatch):
    fake = FakeDocker(exit_code=137)
    with pytest.raises(AssertionError, match="137"):
        smoke(monkeypatch, fake)
    assert cleaned_up(fake)


def write_check(*args):
    return subprocess.run(
        [sys.executable, "-c", smoke_compose.WRITE_CHECK, *map(str, args)],
        capture_output=True,
        text=True,
    )


def test_write_check_rejects_a_writable_filesystem(tmp_path):
    result = write_check(tmp_path, "--", tmp_path)
    assert result.returncode != 0
    assert "Not mounted read-only" in result.stderr


def test_write_check_rejects_missing_writable_dir(tmp_path):
    assert write_check(tmp_path / "absent", "--").returncode != 0


def test_write_check_accepts_writable_dirs(tmp_path):
    assert write_check(tmp_path, "--").returncode == 0
    assert not list(tmp_path.iterdir())
