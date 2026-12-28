"""История партий из публичного API Lichess."""

import json
import os
from datetime import UTC, datetime
from threading import Lock

import httpx

from .errors import LichessError

HOST = os.environ.get("LICHESS_HOST", "https://lichess.org")  # другой адрес нужен для тестов
HEADERS = {"User-Agent": "human-chess/0.1"}
# Lichess отдаёт около 20 партий в секунду, поэтому месяц ограничен.
MAX_GAMES = 200
STANDARD = "ultraBullet,bullet,blitz,rapid,classical,correspondence"
_one_request = Lock()  # Lichess просит не слать запросы параллельно


def _get(path: str, accept: str = "application/json", **params) -> httpx.Response:
    try:
        with _one_request:
            r = httpx.get(HOST + path, params=params, timeout=30,
                          headers=HEADERS | {"Accept": accept})
    except httpx.HTTPError as exc:
        raise LichessError("Lichess не отвечает, попробуйте позже") from exc
    if r.status_code == 404:
        raise LichessError("На Lichess такого игрока нет", 404)
    if r.status_code == 429:
        raise LichessError("Lichess просит подождать, попробуйте через минуту", 503)
    if r.status_code != 200:
        raise LichessError(f"Lichess ответил ошибкой {r.status_code}")
    # Если перечислить в Accept несколько форматов, Lichess выбирает случайный.
    if not r.headers.get("content-type", "").startswith(accept):
        raise LichessError("Lichess прислал неожиданный ответ, попробуйте ещё раз")
    return r


def _games(username: str, **params) -> list[dict]:
    r = _get(f"/api/games/user/{username}", "application/x-ndjson", pgnInJson="true", clocks="false",
             evals="false", perfType=STANDARD, **params)
    return [json.loads(line) for line in r.text.splitlines() if line]


def list_months(username: str) -> list[str]:
    """Месяцы от последней партии до регистрации в виде «2026/12»."""
    latest = _games(username, max=1)
    if not latest:
        return []
    first = _date(_get(f"/api/user/{username}").json()["createdAt"])
    last = _date(latest[0]["createdAt"])
    count = (last.year - first.year) * 12 + last.month - first.month + 1
    index = last.year * 12 + last.month - 1
    return [f"{i // 12}/{i % 12 + 1:02d}" for i in range(index, index - count, -1)]


def list_games(username: str, year: int, month: int) -> list[dict]:
    """Последние партии месяца, новые первыми."""
    start = datetime(year, month, 1, tzinfo=UTC)
    end = datetime(year + month // 12, month % 12 + 1, 1, tzinfo=UTC)
    games = _games(username, max=MAX_GAMES, since=_ms(start), until=_ms(end) - 1)
    return [_summary(g, username.lower()) for g in games if g.get("moves")]


def _date(ms: int) -> datetime:
    return datetime.fromtimestamp(ms / 1000, UTC)


def _ms(date: datetime) -> int:
    return int(date.timestamp() * 1000)


def _summary(game: dict, username: str) -> dict:
    white, black = game["players"]["white"], game["players"]["black"]
    color = "white" if white.get("user", {}).get("id") == username else "black"
    winner = game.get("winner")
    return {
        "url": f"{HOST}/{game['id']}",
        "pgn": game["pgn"],
        "white": _name(white),
        "black": _name(black),
        "white_elo": white.get("rating"),
        "black_elo": black.get("rating"),
        "color": color,
        "result": "draw" if winner is None else "win" if winner == color else "loss",
        "time_class": game["speed"],
        "end_time": game["lastMoveAt"] // 1000,
    }


def _name(player: dict) -> str:
    if "aiLevel" in player:
        return f"Stockfish, уровень {player['aiLevel']}"
    return player.get("user", {}).get("name", "Аноним")
