"""Tests for Config.from_env — written before config.py exists (TDD red step)."""

import pytest

from config import Config


def test_from_env_with_all_required_vars_returns_config(fake_env):
    cfg = Config.from_env(fake_env)
    assert cfg.tg_bot_token == "123456:dummy-token"
    assert cfg.tg_chat_id == 123456789
    assert cfg.bybit_api_key == "dummy-api-key"
    assert cfg.bybit_api_secret == "dummy-api-secret"


def test_from_env_missing_one_var_raises_with_its_name(fake_env):
    del fake_env["BYBIT_API_SECRET"]
    with pytest.raises(ValueError, match="BYBIT_API_SECRET"):
        Config.from_env(fake_env)


def test_from_env_missing_all_required_vars_lists_all_names():
    with pytest.raises(ValueError) as exc_info:
        Config.from_env({})
    message = str(exc_info.value)
    for name in ("TG_BOT_TOKEN", "TG_CHAT_ID", "BYBIT_API_KEY", "BYBIT_API_SECRET"):
        assert name in message


def test_from_env_empty_value_counts_as_missing(fake_env):
    fake_env["TG_BOT_TOKEN"] = ""
    with pytest.raises(ValueError, match="TG_BOT_TOKEN"):
        Config.from_env(fake_env)


def test_tg_chat_id_is_coerced_to_int(fake_env):
    fake_env["TG_CHAT_ID"] = "-100987654321"
    cfg = Config.from_env(fake_env)
    assert cfg.tg_chat_id == -100987654321
    assert isinstance(cfg.tg_chat_id, int)


def test_optional_vars_default_when_absent(fake_env):
    cfg = Config.from_env(fake_env)
    assert cfg.bybit_testnet is False
    assert cfg.alert_threshold_pct == 3.0
    assert cfg.alert_reset_pct == 2.5
    assert cfg.poll_interval_seconds == 900
    assert cfg.min_usd_value == 1.0
    assert cfg.max_coins == 25


def test_optional_override_applied_when_present(fake_env):
    fake_env["ALERT_THRESHOLD_PCT"] = "5.0"
    fake_env["ALERT_RESET_PCT"] = "4.0"
    fake_env["POLL_INTERVAL_SECONDS"] = "60"
    fake_env["MIN_USD_VALUE"] = "2.5"
    fake_env["MAX_COINS"] = "10"
    fake_env["BYBIT_TESTNET"] = "true"
    cfg = Config.from_env(fake_env)
    assert cfg.alert_threshold_pct == 5.0
    assert cfg.alert_reset_pct == 4.0
    assert cfg.poll_interval_seconds == 60
    assert cfg.min_usd_value == 2.5
    assert cfg.max_coins == 10
    assert cfg.bybit_testnet is True


def test_config_is_frozen(fake_env):
    cfg = Config.from_env(fake_env)
    with pytest.raises(Exception):
        cfg.tg_bot_token = "changed"


def test_from_env_defaults_to_os_environ(monkeypatch, fake_env):
    for key, value in fake_env.items():
        monkeypatch.setenv(key, value)
    cfg = Config.from_env()
    assert cfg.tg_chat_id == 123456789
