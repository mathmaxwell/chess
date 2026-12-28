"""Вход через Lichess. Регистрировать приложение не нужно, ID выбираем сами."""

import httpx

from . import oauth
from .lichess import HEADERS, HOST
from .oauth import LoginError


def client_id() -> str:
    return "human-chess"


def start() -> tuple[str, dict]:
    # Права (scope) не запрашиваем: нужен только ник, партии и так открыты.
    return oauth.start("lichess", f"{HOST}/oauth", client_id())


def finish(code: str, state: str, saved: dict | None) -> tuple[str, str]:
    """Возвращает (постоянный ID, ник)."""
    data = oauth.token_request("lichess", client_id(), code, state, saved)
    try:
        with httpx.Client(base_url=HOST, headers=HEADERS, timeout=20) as http:
            response = http.post("/api/token", data=data)
            response.raise_for_status()
            auth = {"Authorization": f"Bearer {response.json()['access_token']}"}
            response = http.get("/api/account", headers=auth)
            response.raise_for_status()
            account = response.json()
            try:
                http.delete("/api/token", headers=auth)  # токен больше не нужен
            except httpx.HTTPError:
                pass
        return account["id"], account["username"]
    except (httpx.HTTPError, KeyError, ValueError) as exc:
        raise LoginError(f"{type(exc).__name__}: {exc}") from exc
