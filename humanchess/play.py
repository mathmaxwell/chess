"""Игра на Lichess через Board API.

Во время партии любая помощь запрещена правилами Lichess, поэтому сервер
не отдаёт подсказки и разбор, пока у пользователя идёт партия.
"""

import json
import time
from collections.abc import AsyncIterator
from typing import Annotated, Literal

import httpx
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from .errors import LichessError
from .lichess import HEADERS, HOST

CACHE_SECONDS = 15
# Поток молчит не дольше нескольких секунд: Lichess шлёт пустые строки.
STREAM_TIMEOUT = httpx.Timeout(20, read=60)
_ongoing: dict[str, tuple[float, list[dict]]] = {}

GameId = Annotated[str, Field(pattern=r"^[A-Za-z0-9]{8}$")]
Uci = Annotated[str, Field(pattern=r"^[a-h][1-8][a-h][1-8][qrbn]?$")]
Action = Literal["abort", "resign", "draw", "decline-draw", "claim-victory"]
PATHS = {"draw": "draw/yes", "decline-draw": "draw/no"}


class NewGame(BaseModel):
    kind: Literal["random", "friend", "computer"]
    minutes: int = Field(ge=3, le=180)
    increment: int = Field(ge=0, le=60)
    rated: bool = False
    color: Literal["random", "white", "black"] = "random"
    username: str = Field("", max_length=30, pattern=r"^[A-Za-z0-9_-]*$")
    level: int = Field(3, ge=1, le=8)


def _auth(token: str) -> dict:
    return HEADERS | {"Authorization": f"Bearer {token}"}


def _check(status: int, body: bytes) -> None:
    if status < 400:
        return
    if status == 401:
        raise LichessError("Lichess больше не разрешает игру, подключите её заново", 409)
    if status == 429:
        raise LichessError("Lichess просит подождать, попробуйте через минуту", 503)
    try:
        error = json.loads(body)["error"]
    except (ValueError, KeyError, TypeError):
        error = f"ошибка {status}"
    raise LichessError(f"Lichess: {error}", 400)


def _request(method: str, path: str, token: str, **kwargs) -> dict:
    try:
        r = httpx.request(method, HOST + path, timeout=20, **kwargs,
                          headers=_auth(token) | {"Accept": "application/json"})
    except httpx.HTTPError as exc:
        raise LichessError("Lichess не отвечает, попробуйте ещё раз") from exc
    _check(r.status_code, r.content)
    return r.json()


# --- Идущие партии -----------------------------------------------------------

def ongoing(user_id: str, token: str, fresh: bool = False) -> list[dict]:
    """Идущие партии с часами (партии по переписке не считаются)."""
    cached = _ongoing.get(user_id)
    if cached and not fresh and time.monotonic() - cached[0] < CACHE_SECONDS:
        return cached[1]
    data = _request("GET", "/api/account/playing", token, params={"nb": 50})
    games = [
        {"id": g["gameId"], "color": g["color"], "opponent": g["opponent"]["username"]}
        for g in data["nowPlaying"] if g["speed"] != "correspondence"
    ]
    _ongoing[user_id] = (time.monotonic(), games)
    return games


def is_playing(user_id: str, token: str) -> bool:
    try:
        return bool(ongoing(user_id, token))
    except LichessError:  # Lichess недоступен: верим последнему известному состоянию
        return bool(_ongoing.get(user_id, (0, []))[1])


def _started(user_id: str, game_id: str) -> None:
    _ongoing[user_id] = (time.monotonic(), [{"id": game_id, "color": "", "opponent": ""}])


def _finished(user_id: str, game_id: str) -> None:
    games = _ongoing.get(user_id, (0, []))[1]
    _ongoing[user_id] = (time.monotonic(), [g for g in games if g["id"] != game_id])


# --- Действия ----------------------------------------------------------------

def move(token: str, game_id: str, uci: str) -> None:
    _request("POST", f"/api/board/game/{game_id}/move/{uci}", token)


def act(token: str, game_id: str, action: Action) -> None:
    _request("POST", f"/api/board/game/{game_id}/{PATHS.get(action, action)}", token)


async def _lines(method: str, path: str, token: str, **kwargs) -> AsyncIterator[str]:
    try:
        async with (
            httpx.AsyncClient(timeout=STREAM_TIMEOUT) as http,
            http.stream(method, HOST + path, headers=_auth(token), **kwargs) as r,
        ):
            if r.status_code >= 400:
                _check(r.status_code, await r.aread())
            async for line in r.aiter_lines():
                yield line.strip()
    except httpx.HTTPError as exc:
        raise LichessError("Связь с Lichess прервалась") from exc


async def watch(user_id: str, token: str, game_id: str) -> AsyncIterator[str]:
    """События партии. Пустые строки нужны, чтобы заметить закрытую страницу."""
    async for line in _lines("GET", f"/api/board/game/stream/{game_id}", token):
        if line:
            event = json.loads(line)
            state = event.get("state", event)
            if "status" in state:
                if state["status"] in ("created", "started"):
                    _started(user_id, game_id)
                else:
                    _finished(user_id, game_id)
        yield line


async def new_game(user_id: str, token: str, request: NewGame) -> AsyncIterator[str]:
    """Ищет соперника. Последняя строка: {"game": ID} или {"error": текст}.

    Если закрыть соединение, Lichess отменит поиск или вызов.
    """
    clock = {"clock.limit": request.minutes * 60, "clock.increment": request.increment}
    game_id = None
    if request.kind == "computer":
        game = await run_in_threadpool(
            _request, "POST", "/api/challenge/ai", token,
            data=clock | {"level": request.level, "color": request.color})
        game_id = game["id"]
    elif request.kind == "friend":
        data = clock | {"rated": str(request.rated).lower(), "color": request.color,
                        "keepAliveStream": "true"}
        challenge_id = done = None
        async for line in _lines("POST", f"/api/challenge/{request.username}", token, data=data):
            if line:
                event = json.loads(line)
                challenge_id = challenge_id or event.get("challenge", event).get("id")
                done = event.get("done", done)
            yield ""
        if done != "accepted":
            yield json.dumps({"error": "Соперник не принял вызов"})
            return
        game_id = challenge_id
    else:
        before = {g["id"] for g in await run_in_threadpool(ongoing, user_id, token, True)}
        data = {"rated": str(request.rated).lower(), "time": request.minutes,
                "increment": request.increment}
        async for _ in _lines("POST", "/api/board/seek", token, data=data):
            yield ""
        # Lichess закрывает поиск без данных, новую партию находим в списке идущих.
        games = await run_in_threadpool(ongoing, user_id, token, True)
        game_id = next((g["id"] for g in games if g["id"] not in before), None)
        if game_id is None:
            yield json.dumps({"error": "Соперник не нашёлся, попробуйте ещё раз"})
            return
    _started(user_id, game_id)
    yield json.dumps({"game": game_id})
