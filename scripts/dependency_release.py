"""Resolve aged dependencies and release only when the production image changes."""

import argparse
import json
import operator
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

PIN = re.compile(r"^([\w.-]+)==([^\s;]+)(?:\s*;\s*(.*?))?\s*(?:\\)?$")
VERSION = re.compile(r"v?(\d+)\.(\d+)\.(\d+)$")
REQUIREMENT = re.compile(r"([A-Za-z0-9][\w.-]*)\s*(?:\[[^\]]*\])?\s*([^;]*?)\s*(?:;\s*(.+))?")
CLAUSE = re.compile(r"(~=|==|!=|>=|<=|>|<)\s*v?(\d+(?:\.\d+)*)(\.\*)?")
COMPARE = {
    "==": operator.eq,
    "!=": operator.ne,
    ">=": operator.ge,
    "<=": operator.le,
    ">": operator.gt,
    "<": operator.lt,
}
# What the Dockerfile puts in the image apart from requirements.lock, plus the file
# that filters it. The lock is compared by graph, so new hashes alone don't count.
IMAGE_PATHS = ("src", "Dockerfile", ".dockerignore")


def normalise(name: str) -> str:
    """Spell a package name the way locks and requirement files can be compared."""
    return re.sub(r"[-_.]+", "-", name).lower()


def lock_graph(content: str) -> frozenset:
    """Compare versions and environment markers, ignoring hashes and comments."""
    graph = set()
    for line in content.splitlines():
        match = PIN.fullmatch(line.rstrip(" \\"))
        if match:
            name, version, marker = match.groups()
            graph.add((normalise(name), version, marker or ""))
    return frozenset(graph)


def requirements(path: Path):
    """Yield (name, specifier, marker) for each direct requirement, following -r."""
    for line in path.read_text().splitlines():
        line = re.sub(r"(^|\s)#.*", "", line).strip()
        if not line:
            continue
        if include := re.fullmatch(r"(?:-r|--requirement)[\s=]*(\S+)", line):
            yield from requirements(path.parent / include[1])
        elif match := REQUIREMENT.fullmatch(line):
            name, specifier, marker = match.groups()
            yield normalise(name), specifier, marker or ""
        else:
            raise ValueError(f"Unsupported line in {path.name}: {line}")


def admits(specifier: str, version: str) -> bool:
    """Say whether a version range includes a locked release (stdlib only)."""
    locked = tuple(map(int, re.match(r"\d+(?:\.\d+)*", version)[0].split(".")))
    result = True
    for clause in filter(None, (part.strip() for part in specifier.split(","))):
        match = CLAUSE.fullmatch(clause)
        if match is None or (match[3] and match[1] not in ("==", "!=")):
            raise ValueError(f"Unsupported version clause: {clause}")
        symbol, bound, wildcard = match.groups()
        target = tuple(map(int, bound.split(".")))
        width = max(len(locked), len(target))
        current = locked + (0,) * (width - len(locked))
        floor = target + (0,) * (width - len(target))
        if wildcard:
            matches = COMPARE[symbol](current[: len(target)], target)
        elif symbol == "~=":
            matches = current >= floor and current[: len(target) - 1] == target[:-1]
        else:
            matches = COMPARE[symbol](current, floor)
        result = result and matches
    return result


def upgrade_constraints(content: str, direct=()) -> str:
    """Keep upgrades in the current major (minor for 0.x), without downgrades.

    A direct range that no longer includes the locked version was changed on
    purpose, so only the range itself bounds that package.
    """
    lines = []
    for name, version, marker in sorted(lock_graph(content)):
        public = version.split("+")[0]
        numbers = public.split(".")
        major = int(numbers[0])
        minor = int(numbers[1]) if len(numbers) > 1 else 0
        bounds = f">={public}"
        if all(admits(spec, public) for required, spec, _ in direct if required == name):
            bounds += f",<{major + 1}" if major else f",<0.{minor + 1}"
        suffix = f" ; {marker}" if marker else ""
        lines.append(f"{name}{bounds}{suffix}")
    return "\n".join(lines) + "\n"


def newest_tag(root: Path) -> str | None:
    """Return the highest stable version tag that is part of the checked-out branch."""
    tags = run("git", "tag", "--merged", "HEAD", "--list", "v*", cwd=root, capture=True)
    return max(
        (tag for tag in tags.splitlines() if VERSION.fullmatch(tag)),
        key=lambda tag: tuple(map(int, VERSION.fullmatch(tag).groups())),
        default=None,
    )


def release_needed(root: Path, lock: Path) -> bool:
    """Say whether an image built from main with this lock differs from the last tag."""
    tag = newest_tag(root)
    if tag is None:
        return True
    if run("git", "diff", "--name-only", tag, "HEAD", "--", *IMAGE_PATHS, cwd=root, capture=True):
        return True
    released = run("git", "show", f"{tag}:requirements.lock", cwd=root, capture=True)
    return lock_graph(released) != lock_graph(lock.read_text())


def next_version(project_version: str, tags: list[str]) -> str:
    """Use existing stable tags as the authority when project metadata lags."""
    versions = [tuple(map(int, VERSION.fullmatch(project_version).groups()))]
    versions.extend(
        tuple(map(int, match.groups())) for tag in tags if (match := VERSION.fullmatch(tag))
    )
    major, minor, patch = max(versions)
    return f"{major}.{minor}.{patch + 1}"


def should_advance_latest(tag: str, published_tags: list[str]) -> bool:
    """Older release retries must not downgrade Watchtower deployments."""
    match = VERSION.fullmatch(tag)
    if match is None:
        raise ValueError(f"Not a stable version tag: {tag}")
    candidate = tuple(map(int, match.groups()))
    return all(
        candidate >= tuple(map(int, published.groups()))
        for value in published_tags
        if (published := VERSION.fullmatch(value))
    )


def latest(root: Path, tag: str) -> None:
    """Compare all published stable releases before updating the latest image."""
    tags = run(
        "gh",
        "api",
        "repos/{owner}/{repo}/releases",
        "--paginate",
        "--jq",
        ".[] | select(.draft == false and .prerelease == false) | .tag_name",
        cwd=root,
        capture=True,
    ).splitlines()
    output(advance_latest=should_advance_latest(tag, tags))


def run(*command, cwd=None, capture=False):
    """Run a tool and fail the workflow if resolution or validation fails."""
    executable = shutil.which(command[0])
    if executable is None:
        raise RuntimeError(f"Required tool is missing: {command[0]}")
    return subprocess.run(
        [executable, *command[1:]],
        cwd=cwd,
        check=True,
        text=True,
        capture_output=capture,
    ).stdout


def output(**values):
    """Expose decisions to Actions, while remaining usable locally."""
    lines = "".join(
        f"{key}={str(value).lower() if isinstance(value, bool) else value}\n"
        for key, value in values.items()
    )
    print(lines, end="")
    if path := os.environ.get("GITHUB_OUTPUT"):
        with Path(path).open("a", encoding="utf-8") as handle:
            handle.write(lines)


def update(root: Path) -> None:
    """Upgrade bounded Python graphs using the three-day quarantine."""
    policy = json.loads((root / ".github/dependency-policy.json").read_text())
    files = ["requirements.lock", "requirements-dev.lock"]
    before = {name: (root / name).read_text() for name in files}

    # A single cutoff applies to all packages selected in this run, including
    # build dependencies resolved by uv; production installs consume the locks.
    with tempfile.TemporaryDirectory(prefix="dependency-constraints-") as temp:
        for name, source in (
            ("requirements.lock", "requirements.txt"),
            ("requirements-dev.lock", "requirements-dev.txt"),
        ):
            constraints = Path(temp) / name
            direct = list(requirements(root / source))
            constraints.write_text(upgrade_constraints(before[name], direct))
            command = [
                "uv",
                "pip",
                "compile",
                source,
                "--output-file",
                name,
                "--universal",
                "--python-version",
                policy["python"],
                "--exclude-newer",
                "3d",
                "--prerelease",
                "disallow",
                "--generate-hashes",
                "--no-header",
                "--no-annotate",
                "--upgrade",
                "--constraint",
                str(constraints),
                "--quiet",
            ]
            if name == "requirements-dev.lock":
                command += ["--constraint", "requirements.lock"]
            run(*command, cwd=root)

    changed = any((root / name).read_text() != content for name, content in before.items())
    output(changed=changed)


def check(root: Path) -> None:
    """Fail when a lock no longer satisfies the requirements it was built from."""
    # Imported here: the other commands run before anything is installed.
    from packaging.markers import Marker
    from packaging.specifiers import SpecifierSet

    def applies(marker):
        return not marker or Marker(marker).evaluate()

    problems = []
    for stem in ("requirements", "requirements-dev"):
        content = (root / f"{stem}.lock").read_text()
        pins = {name: version for name, version, marker in lock_graph(content) if applies(marker)}
        for name, specifier, marker in requirements(root / f"{stem}.txt"):
            if not applies(marker):
                continue
            if name not in pins:
                problems.append(f"{stem}.lock is missing {name}")
            elif not SpecifierSet(specifier).contains(pins[name], prereleases=True):
                problems.append(
                    f"{stem}.lock has {name}=={pins[name]}, but {stem}.txt requires {specifier}"
                )
    if problems:
        hint = "Re-lock with: python scripts/dependency_release.py update"
        sys.exit("\n".join([*problems, hint]))


def bump(root: Path) -> None:
    """Bump project metadata after tests; leave tag creation to the workflow."""
    path = root / "pyproject.toml"
    content = path.read_text()
    match = re.search(r'^version = "([^"]+)"$', content, re.MULTILINE)
    if match is None:
        raise ValueError("pyproject.toml has no project version")
    tags = run("git", "tag", "--list", "v*", cwd=root, capture=True).splitlines()
    version = next_version(match[1], tags)
    content = content[: match.start(1)] + version + content[match.end(1) :]
    path.write_text(content)
    output(version=version)


def main() -> None:
    """Run from the repository root: update, check, decide, or bump after validation."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("update", "check", "decide", "bump", "latest"))
    parser.add_argument("--tag", help="Stable release tag to consider for latest")
    parser.add_argument("--lock", type=Path, help="Production lock that decide would ship")
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    if args.command == "latest":
        if args.tag is None:
            parser.error("latest requires --tag")
        latest(root, args.tag)
    elif args.command == "decide":
        output(release=release_needed(root, args.lock or root / "requirements.lock"))
    else:
        {"update": update, "check": check, "bump": bump}[args.command](root)


if __name__ == "__main__":
    main()
