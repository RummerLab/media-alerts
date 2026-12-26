# RummerLab media alerts

Daily digest of news/media mentions of **Jodie Rummer**, **RummerLab**, **Physioshark**, and **Athletes of the Reef**. Complements Google Alerts and Talkwalker Alerts. It does **not** scrape full article pages.

Each morning it fetches targeted RSS/API sources, dedupes them, and emails new items to `athletesofthereef@gmail.com` in a Google Alerts-style message.

A story run by several outlets appears once, with "Also covered by" links to the others. Headlines are only matched when they are the same words in the same order (ignoring case, punctuation and an outlet suffix; near matches need at least six words), so a reworded copy is listed separately.

## Talkwalker Alerts (use alongside this)

**Search query**

```
"Jodie Rummer" OR "Jodie L. Rummer" OR RummerLab OR "Rummer Lab" OR Physioshark OR "Athletes of the Reef"
```

**Result type:** start with **News** only.

That matches Google Alerts and this digest. Add a second Talkwalker alert for **Blogs** if you want Cosmos/Oceanographic-style sites. Skip **Twitter** and **Discussions** unless you want social noise.

## Sources

| Source | Notes |
| --- | --- |
| Google News RSS (AU) | Targeted keyword search |
| Google News RSS (US) | Catches Independent, Popular Mechanics, Forbes, etc. |
| Google News RSS (UK) | Guardian / Independent UK editions |
| Bing News RSS | Second crawler |
| The Conversation author Atom | [Jodie L. Rummer](https://theconversation.com/profiles/jodie-l-rummer-711270/articles.atom) |
| [GDELT](https://www.gdeltproject.org/) DOC 2.0 | Free global article search; no API key |
| Guardian Open Platform | Optional `THE_GUARDIAN_API_KEY` |
| NewsAPI.org | Optional `NEWS_API_ORG_KEY` (`/v2/everything`). The free Developer plan is [for development and testing only](https://newsapi.org/terms), 100 requests a day, articles 24 hours late; a production digest needs a paid plan |
| [newsapi.ai](https://newsapi.ai/) (Event Registry) | Optional `NEWSAPI_AI_KEY`; full-text search, one token per run, at most the last 30 days. The free 2,000 tokens (not renewed) are [for evaluation only](https://newsapi.ai/terms); ongoing use needs a [paid plan](https://newsapi.ai/plans) |
| Google CSE / etc. | Keys in `.env.example`; sources not wired yet |

Generic outlet firehoses (whole ABC / SMH feeds) from the old Scholar scraper are **not** included. Those created more noise than Google Alerts. This tool only uses search feeds and APIs already scoped to Jodie/the lab.

Own sites (`rummerlab.com`, `jodierummer.com`, `physioshark.org`) are dropped.

## Setup

1. Copy `.env.example` to `.env`.
2. Create a [Gmail App Password](https://myaccount.google.com/apppasswords) for `athletesofthereef@gmail.com` and set `SMTP_PASSWORD`.
3. Optional: register a free [Guardian Open Platform](https://open-platform.theguardian.com/access/) key and/or [NewsAPI](https://newsapi.org/register) or [newsapi.ai](https://newsapi.ai/register) key (check the plan limits under Sources).
4. Run:

```bash
docker compose pull
docker compose up -d --no-build
```

Default schedule: **07:00 Australia/Brisbane**. Set `RUN_ON_START=1` for a first send on container start.

Manual run without waiting:

```bash
docker compose run --rm digest python -m src --once
docker compose run --rm digest python -m src --dry-run
```

Seen URLs are stored in `data/seen.json` so repeats are not emailed again.

A source that fails on 3 days' runs in a row, or a week with nothing at all from any source, sends a short warning to `ALERT_TO` (default: `MAIL_TO`, without `MAIL_CC`), with a monthly reminder while it lasts and a note when it recovers. The record is kept in `data/health.json`. Dry runs neither record nor send.

The scheduler also writes `data/heartbeat`, which the Compose healthcheck reads: the container shows as unhealthy if a run hangs for over 2 hours or a scheduled run is that overdue. Failed sends do not count. Docker only reports this: neither it, plain `docker run` nor Watchtower restarts an unhealthy container, so check `docker compose ps`.

`DATA_DIR` (optional, default `data`) changes the folder that holds `seen.json`. It is mainly for running outside Docker; leave it unset with Compose, which only persists `./data`.

The container runs as a non-root user (`APP_UID`/`APP_GID`, default `1000:1000`), and that user must be able to write `./data`. If your host user isn't 1000, set `APP_UID`/`APP_GID` in `.env` to the output of `id -u` / `id -g`. Images up to v0.0.2 ran as root, so an existing `data/` may be root-owned. Fix it once before upgrading:

```bash
sudo chown -R "${APP_UID:-1000}:${APP_GID:-1000}" data
```

## Mention history

Each item that is emailed, plus any other outlet's copy of the same headline found in that run, is recorded in `data/mentions.jsonl` (title, outlet, URL, published date, feed and first-seen date; no article text). History starts from the upgrade that added it: items emailed earlier are not in it.

```bash
docker compose run --rm digest python -m src --export csv
docker compose run --rm -T digest python -m src --export csv > mentions.csv
docker compose run --rm digest python -m src --export json --since 2026-01-01 --until 2026-12-31
docker compose run --rm digest python -m src --summary month   # or year; mentions per outlet
```

Use `-T` when redirecting to a file, so log messages stay out of it. `--since` and `--until` go by the publication date, or the first-seen date if a feed gave none. CSV values that a spreadsheet could read as a formula get a leading `'`.

## Local tests

Create a virtual environment (Python 3.15 is required):

```bash
python -m venv .venv
```

Activate it on macOS or Linux:

```bash
source .venv/bin/activate
```

Or on Windows:

```bash
.venv/Scripts/activate
```

Then install, lint and test:

```bash
pip install -r requirements-dev.txt
ruff check . --fix && ruff format .
pytest
```

## Protecting the main branch

`.github/rulesets/main.json` is a ruleset for the default branch: changes go through a pull request (no approval needed), the `test`, `images / Build and smoke (amd64)` and `images / Build and smoke (arm64)` checks must pass, and the branch cannot be deleted or force-pushed. It is imported **disabled**, because the nightly job pushes straight to `main` with `GITHUB_TOKEN` and the ruleset would reject that push and its release tag.

To turn it on, as a repository admin:

1. Let the nightly job bypass the rule with a deploy key. Create an SSH key pair, add the public key under **Settings → Deploy keys** with write access, and save the private key as an Actions secret.
2. In `.github/workflows/nightly-minor-deps-release.yml`, give the `commit` job's checkout step that secret as `ssh-key`. A tag pushed with a deploy key starts `docker-release.yml` by itself, so also make the "Choose what to release" step output an empty `ref` after pushing a new tag, or the release runs twice. Merge this before the next step.
3. Under **Settings → Rules → Rulesets**, choose **New ruleset → Import a ruleset** and select `.github/rulesets/main.json`.
4. Add **Deploy keys** to the ruleset's bypass list, set enforcement to **Active**, then check that the next nightly run with changes can still push (a run with no changes pushes nothing).

Every deploy key with write access gets the same bypass, so keep no others. A push made with a deploy key starts the CI workflow on `main`, which a `GITHUB_TOKEN` push does not. Renaming a CI job changes its check name, so update the ruleset at the same time, or pull requests will wait for a check that never reports.

## Container releases and nightly dependency updates

Production Compose pulls GHCR images with native ARM64 (Odroid) and AMD64 support. To deploy or upgrade, run from the existing deployment directory:

```bash
git pull --ff-only
docker compose pull
docker compose up -d --no-build --remove-orphans
docker compose ps
```

Keep the same Compose project name and existing volumes/bind mounts. Keep your `.env` and credentials; do not delete production data. The existing Watchtower installation can follow `latest` using the containers' `com.centurylinklabs.watchtower.enable=true` labels. If Watchtower filters names or scopes, include these containers in that configuration. No second Watchtower instance is needed. Watchtower applies new images, while future Compose and environment changes still need `git pull` and `docker compose up`. GHCR packages must be public for anonymous pulls; alternatively configure registry authentication in Docker and Watchtower.

Set `IMAGE_TAG` in `.env` to a published `vMAJOR.MINOR.PATCH` tag to pin the digest image or roll back. Local builds use `docker compose -f docker-compose.yml -f docker-compose.build.yml up -d --build`.

`docker-release.yml` publishes stable `v*` tag pushes, manual runs with an existing version tag, and calls from the nightly updater. It refreshes remote `main` (callers may still carry a pre-push SHA after an atomic tag push), checks that the tagged commit is part of `main` (its tip or an ancestor of it), validates both native architectures without secrets or upstream services, publishes the GitHub release, then updates the multi-platform `latest` tag only if no newer stable release has been published. Rerunning an older release leaves `latest` unchanged. To publish manually, push an unused stable version tag on `main`, or rerun the Docker release workflow with that existing tag. The normal `GITHUB_TOKEN` needs contents/packages write permission; no PAT is required. Tag publication created by `GITHUB_TOKEN` does not trigger other workflows, so nightly calls the reusable release workflow explicitly.

Nightly updates run at 00:37 Australia/Brisbane. Python direct constraints live in `requirements.txt` and `requirements-dev.txt`; their generated `requirements.lock` and `requirements-dev.lock` pin the full graph with hashes. uv excludes versions uploaded in the last **three days** and keeps upgrades within each locked package's major (within its minor for 0.x), without downgrading; a direct requirement whose range no longer includes the locked version is bounded by that range instead. CI fails if a lock does not satisfy its `.txt`. The age gate reduces exposure to newly compromised releases; it does not guarantee package safety.

A night publishes a patch version, tag, GitHub release and image when what goes into the image differs from the newest stable tag on `main`: `src/`, `Dockerfile`, `.dockerignore`, or the versions in `requirements.lock` (including transitive and platform-specific ones). This covers tonight's dependency update and anything merged since that tag, so merged code ships the same night. With no stable tag yet, the first run publishes one. Changes only to docs, tests, workflows, developer tooling or lockfile hashes do not release; updated locks are still committed after checks, and with no changes the run commits nothing.

Tests, lint, the lock check and, before a release, a local production image smoke test run in a read-only job. A separate job, which runs no updated packages, then decides again, verifies the files and commits them, and the release checks both architectures. The bot refuses to rebase if `main` changed during validation, and pushes the tested commit/tag atomically. Branch rules must allow this bot to push to `main`; failures remain visible in Actions rather than bypassing protections.

When a run creates no new version and the newest stable tag on `main` has no published GitHub release, it retries that release. To roll back, revert the change on `main`; the next night releases the reverted code. To withdraw an unpublished release for good, revert the change and delete its tag: deleting the tag alone only releases the same code again. A reverted dependency also needs a cap in `requirements.txt`, or the next run upgrades it again.

Do not edit generated lockfiles by hand. Nightly uses existing stable tags when choosing the next patch version, even if project metadata previously lagged behind a release.

### Re-locking by hand

Dependabot changes `requirements*.txt` but not the lockfiles, so a major update fails CI's lock check until someone re-locks it. Check out the pull request branch (`gh pr checkout <number>`), activate the Python 3.15 `.venv`, then run:

```bash
version=$(grep -oE '^FROM ghcr\.io/astral-sh/uv:[0-9]+\.[0-9]+\.[0-9]+' Dockerfile)
pip install "uv==${version##*:}"
python scripts/dependency_release.py update
pip install -r requirements-dev.lock
python scripts/dependency_release.py check
pytest
git diff requirements.lock requirements-dev.lock
```

Check that the diff shows the new major version. If Dependabot only raised the upper bound (say `<3` to `<4`), the lock stays on the old major: raise the lower bound in the `.txt` to the new one and run `update` again. The same command also refreshes other packages within their current majors. Then commit the changed files and push to the pull request branch. Dependabot stops rebasing a branch that has other people's commits, and it is not auto-merged.

uv ignores anything uploaded in the last **three days**. If the new version is younger than that, `update` fails to resolve: wait until it is old enough rather than bypassing the age limit.
