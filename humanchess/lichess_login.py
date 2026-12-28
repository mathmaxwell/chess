"""Вход через Lichess: Authorization Code + PKCE.

Регистрировать приложение не нужно, ID выбираем сами.
"""

import base64
import hashlib
import os
import secrets
from urllib.parse import urlencode

import httpx

from .errors import LoginError
from .lichess import HEADERS, HOST

CLIENT_ID = "human-chess"
PLAY_SCOPE = "board:play"
CALLBACK_PATH = "/auth/lichess/callback"


def base_url() -> str:
    return os.environ.get("BASE_URL", "http://localhost:8000").rstrip("/")


def start(play: bool) -> tuple[str, dict]:
    """Адрес страницы входа и данные, которые нужно сохранить в сессии до возврата."""
    saved = {key: secrets.token_urlsafe(48) for key in ("state", "verifier")} | {"play": play}
    digest = hashlib.sha256(saved["verifier"].encode()).digest()
    query = {
        "client_id": CLIENT_ID,
        "redirect_uri": base_url() + CALLBACK_PATH,
        "response_type": "code",
        "state": saved["state"],
        "code_challenge": base64.urlsafe_b64encode(digest).rstrip(b"=").decode(),
        "code_challenge_method": "S256",
    }
    if play:
        query["scope"] = PLAY_SCOPE
    return f"{HOST}/oauth?{urlencode(query)}", saved


def finish(code: str, state: str, saved: dict | None) -> tuple[str, str, str | None]:
    """Возвращает (постоянный ID, ник, ключ для игры, если её разрешили)."""
    if not saved or not secrets.compare_digest(state.encode(), saved["state"].encode()):
        raise LoginError("state не совпал")
    data = {
        "grant_type": "authorization_code",
        "client_id": CLIENT_ID,
        "redirect_uri": base_url() + CALLBACK_PATH,
        "code": code,
        "code_verifier": saved["verifier"],
    }
    try:
        with httpx.Client(base_url=HOST, headers=HEADERS, timeout=20) as http:
            response = http.post("/api/token", data=data)
            response.raise_for_status()
            token = response.json()["access_token"]
            response = http.get("/api/account", headers={"Authorization": f"Bearer {token}"})
            response.raise_for_status()
            account = response.json()
        if not saved["play"]:
            revoke(token)  # для истории партий ключ не нужен
            token = None
        return account["id"], account["username"], token
    except (httpx.HTTPError, KeyError, ValueError) as exc:
        raise LoginError(f"{type(exc).__name__}: {exc}") from exc


def revoke(token: str) -> None:
    try:
        httpx.delete(f"{HOST}/api/token", timeout=20,
                     headers=HEADERS | {"Authorization": f"Bearer {token}"})
    except httpx.HTTPError:
        pass
