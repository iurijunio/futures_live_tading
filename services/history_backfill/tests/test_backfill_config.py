from pathlib import Path

import pytest
from history_backfill.config import (
    DEFAULT_AFTER_CLOSE_MINUTES,
    DEFAULT_FACTOR,
    DEFAULT_FIRST_WAIT,
    DEFAULT_HISTORY_TIMEOUT,
    DEFAULT_HOST,
    DEFAULT_PORT,
    DEFAULT_REQUEST_TIMEOUT,
    DEFAULT_SECOND_HOURS,
    DEFAULT_TRIES,
    TOKEN_ENV,
    load_config,
    load_nats_url,
)

CUSTOM_HOST = "bridge-host"
CUSTOM_PORT = 1234
CUSTOM_TIMEOUT = 1.5
CUSTOM_TRIES = 4
CUSTOM_MINUTES = 10
CUSTOM_FAILURES = 2
CUSTOM_REQUEST = 2
CUSTOM_SECONDS = CUSTOM_MINUTES * 60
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
    assert config.schedule.after_close_delay.total_seconds() == DEFAULT_AFTER_CLOSE_MINUTES * 60
    assert config.schedule.second_delay.total_seconds() == DEFAULT_SECOND_HOURS * 3600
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
        f"[schedule]\nafter_close_delay_minutes = {CUSTOM_MINUTES}\nsecond_delay_hours = 2\n"
        f"[load]\nmax_bridge_failures = {CUSTOM_FAILURES}\nrequest_months = {CUSTOM_REQUEST}\n"
        "[load.earliest]\nZZZZ = 2020-01-01\n",
        encoding="utf-8",
    )

    config = load_config(path)

    assert config.bridge.host == CUSTOM_HOST
    assert config.bridge.port == CUSTOM_PORT
    assert config.store.request_timeout == CUSTOM_TIMEOUT
    assert config.retry.tries == CUSTOM_TRIES
    assert config.schedule.after_close_delay.total_seconds() == CUSTOM_SECONDS
    assert config.load.earliest["ZZZZ"].isoformat() == "2020-01-01"


@pytest.mark.parametrize(
    ("key", "text"),
    [
        ("bridge.host", '[bridge]\nhost = ""\n'),
        ("bridge.port", "[bridge]\nport = 0\n"),
        ("bridge.history_timeout", "[bridge]\nhistory_timeout = 0\n"),
        ("store.nats_url", '[store]\nnats_url = "http://bus"\n'),
        ("store.request_timeout", "request_timeout = 0\n"),
        ("retry.first_wait", "[retry]\nfirst_wait = -1\n"),
        ("retry.factor", "[retry]\nfactor = 0.5\n"),
        ("retry.tries", "[retry]\ntries = 0\n"),
        ("schedule.after_close_delay_minutes", "[schedule]\nafter_close_delay_minutes = -1\n"),
        ("schedule.second_delay_hours", "[schedule]\nsecond_delay_hours = -1\n"),
        ("load.earliest.ZZZZ", '[load.earliest]\nZZZZ = "yesterday"\n'),
    ],
)
def test_invalid_value_names_its_key(key: str, text: str, tmp_path: Path) -> None:
    path = tmp_path / "history_backfill.toml"
    valid_store = "" if key == "store.nats_url" else f"{VALID_STORE}\n"
    path.write_text(valid_store + text + VALID_LOAD, encoding="utf-8")

    with pytest.raises(ValueError, match=key.replace(".", r"\.")):
        load_config(path)


@pytest.mark.parametrize("text", ["", "[store]\nrequest_timeout = 5.0\n"])
def test_missing_nats_url_names_its_key(text: str, tmp_path: Path) -> None:
    path = tmp_path / "history_backfill.toml"
    path.write_text(text, encoding="utf-8")

    with pytest.raises(ValueError, match=r"store\.nats_url is required"):
        load_config(path)
    with pytest.raises(ValueError, match=r"store\.nats_url is required"):
        load_nats_url(path)


def test_load_nats_url_reads_only_the_bus_endpoint(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(TOKEN_ENV, raising=False)
    path = tmp_path / "history_backfill.toml"
    path.write_text('[store]\nnats_url = "nats://bus:4222"\n', encoding="utf-8")

    assert load_nats_url(path) == "nats://bus:4222"


def test_missing_token_is_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(TOKEN_ENV, raising=False)

    with pytest.raises(ValueError, match=TOKEN_ENV):
        load_config()


def test_max_bridge_failures_is_required(tmp_path: Path) -> None:
    path = tmp_path / "history_backfill.toml"
    path.write_text(f"{VALID_STORE}\n[load.earliest]\n", encoding="utf-8")

    with pytest.raises(ValueError, match=r"load\.max_bridge_failures is required"):
        load_config(path)


@pytest.mark.parametrize("value", ["0", "2.5", '"three"', "true"])
def test_max_bridge_failures_must_be_a_whole_number(value: str, tmp_path: Path) -> None:
    path = tmp_path / "history_backfill.toml"
    path.write_text(f"{VALID_STORE}\n[load]\nmax_bridge_failures = {value}\n", encoding="utf-8")

    with pytest.raises(ValueError, match=r"load\.max_bridge_failures must be"):
        load_config(path)
