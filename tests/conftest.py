"""Shared pytest fixtures: network lockdown and a reusable fake env mapping."""

import socket

import pytest


@pytest.fixture(autouse=True)
def block_network(monkeypatch):
    """Block all real network connections for every test automatically."""

    def _blocked_connect(self, *args, **kwargs):
        raise RuntimeError("network access blocked in tests")

    monkeypatch.setattr(socket.socket, "connect", _blocked_connect)


@pytest.fixture
def fake_env() -> dict[str, str]:
    """A clean fake env mapping with all required Config vars set to dummy values."""
    return {
        "TG_BOT_TOKEN": "123456:dummy-token",
        "TG_CHAT_ID": "123456789",
        "BYBIT_API_KEY": "dummy-api-key",
        "BYBIT_API_SECRET": "dummy-api-secret",
    }
