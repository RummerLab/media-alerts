"""Offline release-policy tests; never resolve packages or create releases."""

from pathlib import Path

import pytest

from scripts.dependency_release import (
    lock_graph,
    next_version,
    should_advance_latest,
    upgrade_constraints,
)


def test_hash_only_changes_do_not_release():
    before = "requests==2.34.2 \\\n    --hash=sha256:old\n"
    after = before.replace("old", "new")
    assert lock_graph(before) == lock_graph(after)


def test_transitive_and_platform_changes_release():
    before = "requests==2.34.2\nurllib3==2.8.0 ; sys_platform == 'linux'\n"
    assert lock_graph(before) != lock_graph(before.replace("2.8.0", "2.8.1"))
    assert lock_graph(before) != lock_graph(before.replace("linux", "win32"))


def test_constraints_prevent_major_bumps_and_downgrades():
    content = "Flask==3.1.3\nalpha==0.15.2\ntzdata==2026.2 ; sys_platform == 'win32'\n"
    constraints = upgrade_constraints(content)
    assert "flask>=3.1.3,<4\n" in constraints
    assert "alpha>=0.15.2,<0.16\n" in constraints
    assert "tzdata>=2026.2,<2027 ; sys_platform == 'win32'\n" in constraints


def test_version_uses_latest_stable_tag():
    assert next_version("1.2.1", ["v1.2.2", "v2.0.0-rc.1", "notes"]) == "1.2.3"
    assert next_version("0.1.0", ["v1.0.1"]) == "1.0.2"


def test_single_component_calendar_versions():
    assert (
        upgrade_constraints("openai-whisper==20250625\n") == "openai-whisper>=20250625,<20250626\n"
    )


def test_older_release_retry_cannot_downgrade_latest():
    assert not should_advance_latest("v0.0.3", ["v0.0.4", "v0.0.3"])
    assert not should_advance_latest("v1.9.0", ["v1.10.0"])
    assert should_advance_latest("v1.10.0", ["v1.9.0", "v1.10.0"])
    assert should_advance_latest("v1.10.0", ["v1.9.0", "v2.0.0-rc.1"])
    assert should_advance_latest("v0.0.3", [])


def test_latest_queries_all_published_releases(tmp_path, monkeypatch):
    from scripts import dependency_release

    result = tmp_path / "outputs"
    monkeypatch.setenv("GITHUB_OUTPUT", str(result))

    def fake_github(*command, cwd=None, capture=False):
        assert command[:3] == ("gh", "api", "repos/{owner}/{repo}/releases")
        assert "--paginate" in command
        assert "select(.draft == false and .prerelease == false)" in command[-1]
        assert capture
        return "v0.0.4\nv0.0.3\n"

    monkeypatch.setattr(dependency_release, "run", fake_github)
    dependency_release.latest(tmp_path, "v0.0.3")
    assert result.read_text() == "advance_latest=false\n"


def test_updater_enforces_age_and_production_only_release(tmp_path, monkeypatch):
    import json

    from scripts import dependency_release

    (tmp_path / ".github").mkdir()
    (tmp_path / ".github/dependency-policy.json").write_text(json.dumps({"python": "3.15"}))
    (tmp_path / "requirements.lock").write_text("requests==2.34.2\n")
    (tmp_path / "requirements-dev.lock").write_text("requests==2.34.2\nruff==0.17.3\n")
    write_requirements(tmp_path, "requests>=2,<3\n", "ruff>=0.17,<0.18\n")
    result = tmp_path / "outputs"
    monkeypatch.setenv("GITHUB_OUTPUT", str(result))
    calls = []

    def fake_resolver(*command, cwd=None, capture=False):
        calls.append(command)
        assert command[command.index("--exclude-newer") + 1] == "3d"
        assert "--generate-hashes" in command
        assert "--prerelease" in command
        if "requirements-dev.txt" in command:
            (tmp_path / "requirements-dev.lock").write_text("requests==2.34.2\nruff==0.17.4\n")

    monkeypatch.setattr(dependency_release, "run", fake_resolver)
    dependency_release.update(tmp_path)
    assert len(calls) == 2
    assert result.read_text() == "changed=true\nrelease=false\n"


def test_runtime_transitive_update_releases(tmp_path, monkeypatch):
    import json

    from scripts import dependency_release

    (tmp_path / ".github").mkdir()
    (tmp_path / ".github/dependency-policy.json").write_text(json.dumps({"python": "3.15"}))
    old = "requests==2.34.2\nurllib3==2.8.0\n"
    (tmp_path / "requirements.lock").write_text(old)
    (tmp_path / "requirements-dev.lock").write_text(old)
    write_requirements(tmp_path, "requests>=2,<3\n")
    result = tmp_path / "outputs"
    monkeypatch.setenv("GITHUB_OUTPUT", str(result))

    def fake_resolver(*command, cwd=None, capture=False):
        name = command[command.index("--output-file") + 1]
        (tmp_path / name).write_text(old.replace("2.8.0", "2.8.1"))

    monkeypatch.setattr(dependency_release, "run", fake_resolver)
    dependency_release.update(tmp_path)
    assert result.read_text() == "changed=true\nrelease=true\n"


def write_requirements(root, runtime, development=""):
    (root / "requirements.txt").write_text(runtime)
    (root / "requirements-dev.txt").write_text("-r requirements.txt\n" + development)


@pytest.mark.parametrize(
    "specifier",
    [">=0.18,<0.19", ">=0.17.9", "==0.18.0", "~=0.18.0", "!=0.17.8", "==0.18.*", ">0.17.8"],
)
def test_range_excluding_the_lock_lifts_the_cap(specifier):
    constraints = upgrade_constraints("ruff==0.17.8\n", [("ruff", specifier, "")])
    assert constraints == "ruff>=0.17.8\n"


@pytest.mark.parametrize(
    "specifier",
    ["", ">=0.17,<0.18", ">=0.17.8", "<=0.17.8", "~=0.17.2", "==0.17.*", "!=0.18.*", "<1"],
)
def test_range_admitting_the_lock_keeps_the_cap(specifier):
    constraints = upgrade_constraints("ruff==0.17.8\n", [("ruff", specifier, "")])
    assert constraints == "ruff>=0.17.8,<0.18\n"


def test_unreadable_range_is_reported_rather_than_ignored():
    with pytest.raises(ValueError, match="1.0rc1"):
        upgrade_constraints("ruff==0.17.8\n", [("ruff", ">=1.0rc1", "")])


def test_update_passes_bounded_constraints_and_frees_moved_floors(tmp_path, monkeypatch):
    from scripts import dependency_release

    (tmp_path / ".github").mkdir()
    (tmp_path / ".github/dependency-policy.json").write_text('{"python": "9.9"}')
    runtime = "Python_Dotenv==1.2.4\nrequests==2.34.2\nurllib3==2.8.0\n"
    (tmp_path / "requirements.lock").write_text(runtime)
    (tmp_path / "requirements-dev.lock").write_text(runtime + "ruff==0.17.8\n")
    write_requirements(
        tmp_path,
        "# comment\nrequests[socks]>=3,<4  # moved\npython.dotenv>=1,<2\n",
        "ruff>=0.18 ; python_version >= '3'\n",
    )
    monkeypatch.delenv("GITHUB_OUTPUT", raising=False)
    commands, constraints = [], []

    def fake_resolver(*command, cwd=None, capture=False):
        commands.append(list(command))
        constraints.append(Path(command[command.index("--constraint") + 1]).read_text())

    monkeypatch.setattr(dependency_release, "run", fake_resolver)
    dependency_release.update(tmp_path)

    def expected(source, lock, constraint, *extra):
        return [
            *("uv", "pip", "compile", source, "--output-file", lock),
            *("--universal", "--python-version", "9.9", "--exclude-newer", "3d"),
            *("--prerelease", "disallow", "--generate-hashes", "--no-header"),
            *("--no-annotate", "--upgrade", "--constraint", constraint, "--quiet", *extra),
        ]

    paths = [command[command.index("--constraint") + 1] for command in commands]
    assert commands == [
        expected("requirements.txt", "requirements.lock", paths[0]),
        expected(
            "requirements-dev.txt",
            "requirements-dev.lock",
            paths[1],
            "--constraint",
            "requirements.lock",
        ),
    ]
    bounded = "python-dotenv>=1.2.4,<2\nrequests>=2.34.2\n"
    assert constraints == [
        bounded + "urllib3>=2.8.0,<3\n",
        bounded + "ruff>=0.17.8\nurllib3>=2.8.0,<3\n",
    ]


def write_locks(root, runtime, development):
    (root / "requirements.lock").write_text(runtime)
    (root / "requirements-dev.lock").write_text(development)


def test_check_accepts_matching_locks_and_skips_other_platforms(tmp_path):
    from scripts.dependency_release import check

    write_requirements(
        tmp_path,
        "Requests>=2,<3\ntzdata>=9 ; python_version < '3'\n",
        "ruff>=0.17,<0.18\n",
    )
    runtime = "requests==2.34.2 \\\n    --hash=sha256:x\nrequests==1.0 ; python_version < '3'\n"
    write_locks(tmp_path, runtime, runtime + "ruff==0.17.8\n")
    check(tmp_path)


def test_check_reports_missing_and_out_of_range_packages(tmp_path):
    from scripts.dependency_release import check

    write_requirements(tmp_path, "requests>=3\n", "ruff>=0.18\npytest>=9\n")
    write_locks(
        tmp_path,
        "requests==2.34.2\n",
        "requests==2.34.2\nruff==0.17.8\npytest==9.2.0 ; python_version < '3'\n",
    )
    with pytest.raises(SystemExit) as failure:
        check(tmp_path)
    message = str(failure.value)
    assert "requirements.lock has requests==2.34.2, but requirements.txt requires >=3" in message
    assert "requirements-dev.lock has ruff==0.17.8" in message
    assert "requirements-dev.lock is missing pytest" in message
    assert "dependency_release.py update" in message


def test_bump_writes_the_next_version(tmp_path, monkeypatch):
    from scripts import dependency_release

    project = tmp_path / "pyproject.toml"
    project.write_text('[project]\nversion = "0.0.9"\nrequires-python = ">=3"\n')
    result = tmp_path / "outputs"
    monkeypatch.setenv("GITHUB_OUTPUT", str(result))
    monkeypatch.setattr(dependency_release, "run", lambda *command, **_: "v0.0.9\nv0.0.11\n")
    dependency_release.bump(tmp_path)
    assert project.read_text() == '[project]\nversion = "0.0.12"\nrequires-python = ">=3"\n'
    assert result.read_text() == "version=0.0.12\n"
