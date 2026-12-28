"""Вход через Chess.com (OpenID Connect)."""

import os
import secrets
import ssl
from functools import lru_cache

import certifi
import httpx
import jwt

from . import oauth
from .chesscom import user_agent
from .oauth import LoginError

ISSUER = "https://oauth.chess.com"


def client_id() -> str | None:
    return os.environ.get("CHESSCOM_CLIENT_ID") or None


def start() -> tuple[str, dict]:
    nonce = secrets.token_urlsafe(48)
    url, saved = oauth.start("chesscom", f"{ISSUER}/authorize", client_id(),
                             scope="openid profile", nonce=nonce)
    return url, saved | {"nonce": nonce}


def finish(code: str, state: str, saved: dict | None) -> tuple[str, str]:
    """Проверяет ответ Chess.com и возвращает (постоянный ID, ник)."""
    data = oauth.token_request("chesscom", client_id(), code, state, saved)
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
