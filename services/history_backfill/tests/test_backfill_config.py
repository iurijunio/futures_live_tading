from pathlib import Path

import pytest
from history_backfill.config import (
    DEFAULT_FACTOR,
    DEFAULT_FIRST_WAIT,
    DEFAULT_HISTORY_TIMEOUT,
    DEFAULT_HOST,
    DEFAULT_PORT,
    DEFAULT_REQUEST_TIMEOUT,
    DEFAULT_TRIES,
    DEFAULT_UPDATE_HOURS,
    TOKEN_ENV,
    load_config,
)

CUSTOM_HOST = "bridge-host"
CUSTOM_PORT = 1234
CUSTOM_TIMEOUT = 1.5
CUSTOM_TRIES = 4
CUSTOM_HOURS = 2
CUSTOM_FAILURES = 2
CUSTOM_REQUEST = 2
CUSTOM_SECONDS = CUSTOM_HOURS * 3600
VALID_STORE = '[store]\nnats_url = "nats://127.0.0.1:4222"'
REPO_BRIDGE_FAILURES = 3
REPO_REQUEST_MONTHS = 1
VALID_LOAD = "[load]\nmax_bridge_failures = 3\nrequest_months = 1\n"


@pytest.fixture(autouse=True)
def token(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(TOKEN_ENV, "test-token")


def test_defaults_come_from_the_service_file() -> None:
    config = load_config()

    assert config.bridge.host == DEFAULT_HOST
    assert config.bridge.port == DEFAULT_PORT
    assert config.bridge.history_timeout == DEFAULT_HISTORY_TIMEOUT
    assert config.store.nats_url == "nats://127.0.0.1:4222"
    assert config.store.request_timeout == DEFAULT_REQUEST_TIMEOUT
    assert (config.retry.first_wait, config.retry.factor, config.retry.tries) == (
        DEFAULT_FIRST_WAIT,
        DEFAULT_FACTOR,
        DEFAULT_TRIES,
    )
    assert config.schedule.update_delay.total_seconds() == DEFAULT_UPDATE_HOURS * 3600
    assert config.load.max_bridge_failures == REPO_BRIDGE_FAILURES
    assert config.load.request_months == REPO_REQUEST_MONTHS
    assert config.load.earliest == {}
    assert config.token == "test-token"


def test_custom_values_and_earliest_date(tmp_path: Path) -> None:
    path = tmp_path / "history_backfill.toml"
    path.write_text(
        f'[bridge]\nhost = "{CUSTOM_HOST}"\nport = {CUSTOM_PORT}\nhistory_timeout = 5.0\n'
        '[store]\nnats_url = "nats://bus:4222"\n'
        f"request_timeout = {CUSTOM_TIMEOUT}\n"
        f"[retry]\nfirst_wait = 0.25\nfactor = 3.0\ntries = {CUSTOM_TRIES}\n"
        f"[schedule]\nupdate_delay_hours = {CUSTOM_HOURS}\n"
        f"[load]\nmax_bridge_failures = {CUSTOM_FAILURES}\nrequest_months = {CUSTOM_REQUEST}\n"
        "[load.earliest]\nZZZZ = 2020-01-01\n",
        encoding="utf-8",
    )

    config = load_config(path)

    assert config.bridge.host == CUSTOM_HOST
    assert config.bridge.port == CUSTOM_PORT
    assert config.store.request_timeout == CUSTOM_TIMEOUT
    assert config.retry.tries == CUSTOM_TRIES
    assert config.schedule.update_delay.total_seconds() == CUSTOM_SECONDS
    assert config.load.earliest["ZZZZ"].isoformat() == "2020-01-01"


STORE_BLOCK = f"{VALID_STORE}\n"


@pytest.mark.parametrize(
    ("prefix", "text", "suffix", "match"),
    [
        (STORE_BLOCK, '[bridge]\nhost = ""\n', VALID_LOAD, r"bridge\.host"),
        (STORE_BLOCK, "[bridge]\nport = 0\n", VALID_LOAD, r"bridge\.port"),
        (STORE_BLOCK, "[bridge]\nhistory_timeout = 0\n", VALID_LOAD, r"bridge\.history_timeout"),
        ("", '[store]\nnats_url = "http://bus"\n', VALID_LOAD, r"store\.nats_url"),
        (STORE_BLOCK, "request_timeout = 0\n", VALID_LOAD, r"store\.request_timeout"),
        (STORE_BLOCK, "[retry]\nfirst_wait = -1\n", VALID_LOAD, r"retry\.first_wait"),
        (STORE_BLOCK, "[retry]\nfactor = 0.5\n", VALID_LOAD, r"retry\.factor"),
        (STORE_BLOCK, "[retry]\ntries = 0\n", VALID_LOAD, r"retry\.tries"),
        (STORE_BLOCK, "[schedule]\nupdate_delay_hours = -1\n", VALID_LOAD, r"schedule\.update_delay_hours"),
        (STORE_BLOCK, '[load.earliest]\nZZZZ = "yesterday"\n', VALID_LOAD, r"load\.earliest\.ZZZZ"),
        ("", "", VALID_LOAD, r"store\.nats_url is required"),
        ("", "[store]\nrequest_timeout = 5.0\n", VALID_LOAD, r"store\.nats_url is required"),
        (STORE_BLOCK, "[load.earliest]\n", "", r"load\.max_bridge_failures is required"),
        *[
            (
                STORE_BLOCK,
                f"[load]\nmax_bridge_failures = {value}\n",
                "",
                r"load\.max_bridge_failures must be",
            )
            for value in ("0", "2.5", '"three"', "true")
        ],
    ],
)
def test_invalid_value_names_its_key(prefix: str, text: str, suffix: str, match: str, tmp_path: Path) -> None:
    path = tmp_path / "history_backfill.toml"
    path.write_text(prefix + text + suffix, encoding="utf-8")

    with pytest.raises(ValueError, match=match):
        load_config(path)


def test_missing_token_is_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(TOKEN_ENV, raising=False)

    with pytest.raises(ValueError, match=TOKEN_ENV):
        load_config()
