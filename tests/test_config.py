import os
import runpy
from pathlib import Path

import dotenv
import pytest

CONFIG = Path(__file__).resolve().parents[1] / "src" / "config.py"


@pytest.fixture
def load(monkeypatch):
    """Evaluate a private copy of config.py against only the given variables."""
    monkeypatch.setattr(dotenv, "load_dotenv", lambda *args, **kwargs: False)

    def _load(**env):
        monkeypatch.setattr(os, "environ", env)
        return runpy.run_path(str(CONFIG))

    return _load


DEFAULTS = {
    "DATA_DIR": "data",
    "SEEN_PATH": os.path.join("data", "seen.json"),
    "SMTP_HOST": "smtp.gmail.com",
    "SMTP_PORT": 587,
    "DIGEST_HOUR": 7,
    "DIGEST_MINUTE": 0,
    "LOOKBACK_DAYS": 7,
    "RUN_ON_START": False,
}


@pytest.mark.parametrize("blank", [None, "", "   "])
def test_unset_or_blank_uses_defaults(load, blank):
    names = [name for name in DEFAULTS if name != "SEEN_PATH"]
    config = load(**({} if blank is None else dict.fromkeys(names, blank)))

    assert {name: config[name] for name in DEFAULTS} == DEFAULTS


@pytest.mark.parametrize(
    ("name", "minimum", "maximum"),
    [
        ("SMTP_PORT", 1, 65535),
        ("DIGEST_HOUR", 0, 23),
        ("DIGEST_MINUTE", 0, 59),
        ("LOOKBACK_DAYS", 1, 90),
    ],
)
def test_integer_range(load, name, minimum, maximum):
    for value in (minimum, maximum):
        assert load(**{name: f" {value} "})[name] == value
    for value in (minimum - 1, maximum + 1):
        with pytest.raises(ValueError, match=f"{name} must be between {minimum} and {maximum}"):
            load(**{name: str(value)})


@pytest.mark.parametrize("name", ["SMTP_PORT", "DIGEST_HOUR", "DIGEST_MINUTE", "LOOKBACK_DAYS"])
def test_non_integer_names_variable_without_echoing_value(load, name):
    with pytest.raises(ValueError, match=f"{name} must be a whole number") as error:
        load(**{name: "hunter2"})

    assert "hunter2" not in str(error.value)
    assert error.value.__suppress_context__


@pytest.mark.parametrize(
    ("value", "expected"),
    [("1", True), ("true", True), ("YES", True), (" on ", True), ("0", False), ("off", False)],
)
def test_run_on_start(load, value, expected):
    assert load(RUN_ON_START=value)["RUN_ON_START"] is expected


@pytest.mark.parametrize("blank", [None, "", "  "])
def test_mail_from_falls_back_to_smtp_user(load, blank):
    env = {"SMTP_USER": "sender@example.org"}
    if blank is not None:
        env["MAIL_FROM"] = blank

    assert load(**env)["MAIL_FROM"] == "sender@example.org"


def test_blank_mail_to_stays_empty(load):
    assert load(MAIL_TO=" ")["MAIL_TO"] == []


def test_recipient_lists_are_split(load):
    config = load(MAIL_TO="a@example.org, b@example.org,", MAIL_CC="c@example.org")

    assert config["MAIL_TO"] == ["a@example.org", "b@example.org"]
    assert config["MAIL_CC"] == ["c@example.org"]
