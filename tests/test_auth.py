"""Авторизация: разбор OAuth-ссылок, токен, device flow."""

from __future__ import annotations

import json
import stat
import time
from pathlib import Path

import pytest

from ymdownloader import auth
from ymdownloader.auth import (
    AuthService,
    TokenData,
    TokenParseError,
    TokenStore,
    build_oauth_url,
    parse_token_input,
)

_TOKEN = "y0_AgAAAABtesttokenvalue0123456789"


def test_build_oauth_url() -> None:
    url = build_oauth_url()
    assert url.startswith("https://oauth.yandex.ru/authorize?")
    assert "response_type=token" in url
    assert f"client_id={auth.OAUTH_CLIENT_ID}" in url


def test_parse_implicit_fragment() -> None:
    token = parse_token_input(
        "https://music.yandex.ru/#access_token=abc123&token_type=bearer&expires_in=31536000"
    )
    assert token.access_token == "abc123"
    assert token.token_type == "bearer"
    assert token.expires_in == 31536000


def test_parse_query_string_and_encoded_values() -> None:
    token = parse_token_input(
        "https://oauth.yandex.ru/authorize?response_type=token"
        "&access_token=abc%2B123&token_type=bearer&expires_in=3600"
    )
    assert token.access_token == "abc+123"
    assert token.expires_in == 3600


def test_parse_json_and_raw_token() -> None:
    payload = json.dumps(
        {"access_token": _TOKEN, "token_type": "bearer", "expires_in": 86400, "refresh_token": "r"}
    )
    token = parse_token_input(payload)
    assert token.access_token == _TOKEN
    assert token.refresh_token == "r"

    raw = parse_token_input(_TOKEN)
    assert raw.access_token == _TOKEN
    assert raw.expires_in == 0


def test_parse_oauth_error() -> None:
    with pytest.raises(TokenParseError, match="ошибку входа"):
        parse_token_input(
            "https://music.yandex.ru/#error=access_denied&error_description=User%20denied"
        )


@pytest.mark.parametrize("value", ["", "   ", "short", "ссылка без токена", "https://music.yandex.ru/"] )
def test_parse_invalid(value: str) -> None:
    with pytest.raises(TokenParseError):
        parse_token_input(value)


def test_token_expiry() -> None:
    fresh = TokenData(access_token="x", expires_in=3600)
    assert not fresh.is_expired()

    old = TokenData(access_token="x", expires_in=100, obtained_at=time.time() - 500)
    assert old.is_expired()

    edge = TokenData(access_token="x", expires_in=100, obtained_at=time.time() - 50)
    assert edge.is_expired(margin=60)
    assert not edge.is_expired(margin=0)


def test_token_store_roundtrip_and_permissions(tmp_path: Path) -> None:
    path = tmp_path / "token.json"
    store = TokenStore(path)
    token = TokenData(access_token=_TOKEN, expires_in=3600, refresh_token="refresh")
    store.save(token)

    assert path.exists()
    assert stat.S_IMODE(path.stat().st_mode) == 0o600

    loaded = store.load()
    assert loaded is not None
    assert loaded.access_token == _TOKEN
    assert loaded.expires_in == 3600
    assert loaded.refresh_token == "refresh"

    store.clear()
    assert not path.exists()
    assert store.load() is None


def test_token_store_removes_corrupt_file(tmp_path: Path) -> None:
    path = tmp_path / "token.json"
    path.write_text("{это не json", encoding="utf-8")
    store = TokenStore(path)
    assert store.load() is None
    assert not path.exists()


@pytest.mark.asyncio
async def test_device_login_uses_callback_and_returns_token(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: dict[str, object] = {}

    class FakeOAuth:
        access_token = _TOKEN
        token_type = "bearer"
        expires_in = 31536000
        refresh_token = "refresh-token"

    class FakeClient:
        def __init__(self, token: str | None = None) -> None:
            captured["token"] = token

        async def device_auth(self, **kwargs):
            captured.update(kwargs)
            await kwargs["on_code"]("ABCD-EFGH")
            return FakeOAuth()

    async def on_code(code: str) -> None:
        captured["code"] = code

    monkeypatch.setattr(auth, "ClientAsync", FakeClient)
    token = await AuthService.device_login(on_code=on_code, should_cancel=lambda: False)

    assert captured["code"] == "ABCD-EFGH"
    assert captured["device_name"] == "YM Downloader"
    assert token.access_token == _TOKEN
    assert token.expires_in == 31536000
    assert token.refresh_token == "refresh-token"
