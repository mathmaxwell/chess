"""Общая часть входа через шахматные площадки: Authorization Code + PKCE."""

import base64
import hashlib
import os
import secrets
from urllib.parse import urlencode


class LoginError(Exception):
    pass


def base_url() -> str:
    return os.environ.get("BASE_URL", "http://localhost:8000").rstrip("/")


def callback_url(platform: str) -> str:
    return f"{base_url()}/auth/{platform}/callback"


def start(platform: str, authorize_url: str, client_id: str, **extra) -> tuple[str, dict]:
    """Адрес страницы входа и данные, которые нужно сохранить в сессии до возврата."""
    saved = {key: secrets.token_urlsafe(48) for key in ("state", "verifier")}
    digest = hashlib.sha256(saved["verifier"].encode()).digest()
    query = urlencode({
        "client_id": client_id,
        "redirect_uri": callback_url(platform),
        "response_type": "code",
        "state": saved["state"],
        "code_challenge": base64.urlsafe_b64encode(digest).rstrip(b"=").decode(),
        "code_challenge_method": "S256",
        **extra,
    })
    return f"{authorize_url}?{query}", saved


def token_request(platform: str, client_id: str, code: str, state: str, saved: dict | None) -> dict:
    """Проверяет state и собирает запрос на обмен кода."""
    if not saved or not secrets.compare_digest(state.encode(), saved["state"].encode()):
        raise LoginError("state не совпал")
    return {
        "grant_type": "authorization_code",
        "client_id": client_id,
        "redirect_uri": callback_url(platform),
        "code": code,
        "code_verifier": saved["verifier"],
    }
