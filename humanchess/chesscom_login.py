"""Вход через Chess.com: OpenID Connect, Authorization Code + PKCE."""

import base64
import hashlib
import os
import secrets
import ssl
from functools import lru_cache
from urllib.parse import urlencode

import certifi
import httpx
import jwt

from .chesscom import user_agent

ISSUER = "https://oauth.chess.com"
CALLBACK_PATH = "/auth/chesscom/callback"


class LoginError(Exception):
    pass


def client_id() -> str | None:
    return os.environ.get("CHESSCOM_CLIENT_ID") or None


def base_url() -> str:
    return os.environ.get("BASE_URL", "http://localhost:8000").rstrip("/")


def start() -> tuple[str, dict]:
    """Адрес страницы входа и данные, которые нужно сохранить в сессии до возврата."""
    saved = {key: secrets.token_urlsafe(48) for key in ("state", "nonce", "verifier")}
    digest = hashlib.sha256(saved["verifier"].encode()).digest()
    query = urlencode({
        "client_id": client_id(),
        "redirect_uri": base_url() + CALLBACK_PATH,
        "response_type": "code",
        "scope": "openid profile",
        "state": saved["state"],
        "nonce": saved["nonce"],
        "code_challenge": base64.urlsafe_b64encode(digest).rstrip(b"=").decode(),
        "code_challenge_method": "S256",
    })
    return f"{ISSUER}/authorize?{query}", saved


def finish(code: str, state: str, saved: dict) -> tuple[str, str]:
    """Проверяет ответ Chess.com и возвращает (постоянный ID, ник)."""
    if not saved or not secrets.compare_digest(state.encode(), saved["state"].encode()):
        raise LoginError("state не совпал")
    data = {
        "grant_type": "authorization_code",
        "client_id": client_id(),
        "redirect_uri": base_url() + CALLBACK_PATH,
        "code": code,
        "code_verifier": saved["verifier"],
    }
    if secret := os.environ.get("CHESSCOM_CLIENT_SECRET"):
        data["client_secret"] = secret
    try:
        response = httpx.post(f"{ISSUER}/token", data=data, timeout=20,
                              headers={"User-Agent": user_agent()})
        response.raise_for_status()
        token = response.json()["id_token"]
        claims = jwt.decode(
            token, _signing_key(token), algorithms=["RS256"],
            audience=client_id(), issuer=ISSUER,
            options={"require": ["exp", "iat", "sub", "aud", "iss"]},
        )
        if not secrets.compare_digest(str(claims.get("nonce")).encode(), saved["nonce"].encode()):
            raise LoginError("nonce не совпал")
        return str(claims["sub"]), claims["preferred_username"]
    except (httpx.HTTPError, jwt.PyJWTError, KeyError, ValueError) as exc:
        raise LoginError(f"{type(exc).__name__}: {exc}") from exc


@lru_cache(maxsize=1)
def _keys() -> jwt.PyJWKClient:
    return jwt.PyJWKClient(
        f"{ISSUER}/certs", headers={"User-Agent": user_agent()}, timeout=20,
        ssl_context=ssl.create_default_context(cafile=certifi.where()),
    )


def _signing_key(token: str):
    return _keys().get_signing_key_from_jwt(token).key
