"""Offline smoke-script tests; Docker is always faked."""

import json
import os
import subprocess
import sys
from types import SimpleNamespace

import pytest

from scripts import smoke_container


class FakeDocker:
    """Record docker commands and answer them like a single container."""

    def __init__(self, user="appuser", running=True, logs="Sleeping", health=None, fail=None):
        self.calls = []
        self.state = {"Running": running}
        if health:
            self.state["Health"] = {"Status": health}
        self.user = user
        self.logs = logs
        self.fail = fail

    def __call__(self, command, **kwargs):
        args = list(command[1:])
        self.calls.append(args)
        if self.fail and self.fail(args):
            raise subprocess.CalledProcessError(1, command)
        stdout = ""
        if args[0] == "run":
            stdout = "abc123\n"
        elif args[0] == "inspect":
            stdout = json.dumps([{"Config": {"User": self.user}, "State": self.state}])
        return SimpleNamespace(stdout=stdout, stderr=self.logs)

    @property
    def execs(self):
        return [args for args in self.calls if args[0] == "exec"]


def is_write_check(args):
    return args[0] == "exec" and "/app/data" in args


def smoke(monkeypatch, fake):
    clock = iter(range(0, 10_000, 30))
    monkeypatch.setattr(smoke_container.subprocess, "run", fake)
    monkeypatch.setattr(smoke_container.time, "monotonic", lambda: next(clock))
    monkeypatch.setattr(smoke_container.time, "sleep", lambda _: None)
    monkeypatch.setattr(sys, "argv", ["smoke_container.py", "--image", "image:tag"])
    smoke_container.main()


def removed(fake):
    return fake.calls[-1] == ["rm", "--force", "abc123"]


def test_ready_container_has_permissions_checked(monkeypatch):
    fake = FakeDocker()
    smoke(monkeypatch, fake)
    check = next(args for args in fake.execs if is_write_check(args))
    assert check[-3:] == ["/app/data", "/app/src", "/opt/venv"]
    assert removed(fake)


def test_healthcheck_does_not_change_readiness(monkeypatch):
    fake = FakeDocker(health="healthy")
    smoke(monkeypatch, fake)
    assert any(is_write_check(args) for args in fake.execs)
    assert not any("playwright" in part for args in fake.execs for part in args)


@pytest.mark.parametrize("user", ["", "root", "0"])
def test_root_user_fails(monkeypatch, user):
    fake = FakeDocker(user=user)
    with pytest.raises(AssertionError, match="non-root"):
        smoke(monkeypatch, fake)
    assert removed(fake)


def test_exited_container_fails(monkeypatch):
    fake = FakeDocker(running=False)
    with pytest.raises(AssertionError, match="exited"):
        smoke(monkeypatch, fake)
    assert removed(fake)


def test_container_that_never_sleeps_times_out(monkeypatch):
    fake = FakeDocker(logs="starting")
    with pytest.raises(RuntimeError, match="ready"):
        smoke(monkeypatch, fake)
    assert removed(fake)


def test_failed_permission_check_fails(monkeypatch):
    fake = FakeDocker(fail=is_write_check)
    with pytest.raises(subprocess.CalledProcessError):
        smoke(monkeypatch, fake)
    assert removed(fake)


def test_container_is_removed_when_logs_fail(monkeypatch):
    fake = FakeDocker(fail=lambda args: args[0] == "logs")
    with pytest.raises(subprocess.CalledProcessError):
        smoke(monkeypatch, fake)
    assert removed(fake)


@pytest.fixture
def tree(tmp_path):
    """A writable data dir beside read-only code, restored for cleanup."""
    data, code = tmp_path / "data", tmp_path / "code"
    data.mkdir()
    (code / "package").mkdir(parents=True)
    module = code / "package" / "module.py"
    module.write_text("")
    paths = [module, code / "package", code]
    for path in paths:
        path.chmod(path.stat().st_mode & ~0o222)
    yield data, code, module
    for path in reversed(paths):
        path.chmod(path.stat().st_mode | 0o200)


def write_check(data, code):
    return subprocess.run(
        [sys.executable, "-c", smoke_container.WRITE_CHECK, str(data), str(code)],
        capture_output=True,
        text=True,
    )


unprivileged = pytest.mark.skipif(os.geteuid() == 0, reason="root can write anywhere")


@unprivileged
def test_write_check_accepts_read_only_code(tree):
    data, code, _ = tree
    assert write_check(data, code).returncode == 0
    assert not list(data.iterdir())


@unprivileged
def test_write_check_rejects_writable_file_inside_read_only_code(tree):
    data, code, module = tree
    module.chmod(0o644)
    result = write_check(data, code)
    assert result.returncode != 0
    assert str(module) in result.stderr


@unprivileged
def test_write_check_rejects_read_only_data(tree):
    _, code, _ = tree
    assert write_check(code, code).returncode != 0


def test_write_check_rejects_missing_code(tmp_path):
    result = write_check(tmp_path, tmp_path / "absent")
    assert result.returncode != 0
    assert "Missing" in result.stderr
