"""Keep every test away from the developer's settings, the network and real email."""

import os
import smtplib
import socket
import sys

import pytest

# src.config calls load_dotenv() and reads the environment when first imported,
# so this has to happen before any test module imports src.
os.environ["PYTHON_DOTENV_DISABLED"] = "1"
_APP_PREFIXES = ("SMTP_", "MAIL_", "DIGEST_")
_APP_NAMES = {
    "THE_GUARDIAN_API_KEY",
    "NEWS_API_ORG_KEY",
    "NEWSAPI_AI_KEY",
    "NEWSAPI_COM_KEY",
    "GOOGLE_API_KEY",
    "GOOGLE_CX_ID",
    "SCRAPER_API_KEY",
    "LOOKBACK_DAYS",
    "RUN_ON_START",
    "ALERT_TO",
    "DATA_DIR",
    "TZ",
}
for _name in list(os.environ):
    if _name.startswith(_APP_PREFIXES) or _name in _APP_NAMES:
        del os.environ[_name]


class BlockedInTestsError(RuntimeError):
    pass


def _refuse_network(*args: object, **kwargs: object) -> None:
    raise BlockedInTestsError("Real network access is blocked in tests; fake the request")


def _refuse_smtp(*args: object, **kwargs: object) -> None:
    raise BlockedInTestsError("Real SMTP is blocked in tests; fake smtplib.SMTP")


@pytest.fixture(autouse=True)
def _isolate(monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
    for name in ("connect", "connect_ex", "sendto"):
        monkeypatch.setattr(socket.socket, name, _refuse_network)
    monkeypatch.setattr(socket, "getaddrinfo", _refuse_network)
    # Patching connect (SMTP_SSL inherits it) leaves both classes usable as mock specs.
    monkeypatch.setattr(smtplib.SMTP, "connect", _refuse_smtp)

    # Failed fetches are retried: never really wait, and give each test a full budget.
    from src.sources import _retry

    monkeypatch.setattr(_retry, "_sleep", lambda seconds: None)
    monkeypatch.setattr(_retry, "_stopping", False)
    monkeypatch.setattr(_retry, "_run_spent", 0.0)

    import src.state  # noqa: F401  (loads config and state so they can be redirected)

    data_dir = tmp_path / "data"
    paths = {"DATA_DIR": str(data_dir), "SEEN_PATH": str(data_dir / "seen.json")}
    # The environment covers importlib.reload(src.config); the attributes cover
    # modules that already imported the names.
    monkeypatch.setenv("DATA_DIR", paths["DATA_DIR"])
    for module_name, module in list(sys.modules.items()):
        if module_name == "src" or module_name.startswith("src."):
            for attribute, value in paths.items():
                if hasattr(module, attribute):
                    monkeypatch.setattr(module, attribute, value)
