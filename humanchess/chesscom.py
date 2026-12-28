"""История партий из публичного API Chess.com (пароль пользователя не нужен)."""

import os
import re

import httpx

BASE = "https://api.chess.com/pub/player"
USERNAME = re.compile(r"[A-Za-z0-9_-]{2,50}")
DRAWS = {"agreed", "repetition", "stalemate", "insufficient", "50move", "timevsinsufficient"}


class ChesscomError(Exception):
    def __init__(self, message: str, status: int = 502):
        super().__init__(message)
        self.status = status


def user_agent() -> str:
    """Chess.com просит указывать в User-Agent контакт разработчика."""
    contact = os.environ.get("CHESSCOM_CONTACT")
    return "human-chess/0.1" + (f" (contact: {contact})" if contact else "")


def _get(path: str) -> dict:
    try:
        r = httpx.get(f"{BASE}/{path}", timeout=20, follow_redirects=True,
                      headers={"User-Agent": user_agent()})
    except httpx.HTTPError as exc:
        raise ChesscomError("Chess.com не отвечает, попробуйте позже") from exc
    if r.status_code in (404, 410):
        raise ChesscomError("На Chess.com такого игрока или партий нет", 404)
    if r.status_code == 429:
        raise ChesscomError("Chess.com просит подождать, попробуйте через минуту", 503)
    if r.status_code != 200:
        raise ChesscomError(f"Chess.com ответил ошибкой {r.status_code}")
    return r.json()


def find_player(username: str) -> str:
    """Проверяет, что игрок существует, и возвращает его ник."""
    if not USERNAME.fullmatch(username):
        raise ChesscomError("Некорректный ник Chess.com", 422)
    return _get(username.lower())["username"]


def list_months(username: str) -> list[str]:
    """Месяцы с партиями в виде «2026/12», новые первыми."""
    archives = _get(f"{username.lower()}/games/archives")["archives"]
    return ["/".join(url.split("/")[-2:]) for url in reversed(archives)]


def list_games(username: str, year: int, month: int) -> list[dict]:
    """Партии за месяц, новые первыми. Варианты (Chess960 и др.) пропускаются."""
    data = _get(f"{username.lower()}/games/{year}/{month:02d}")
    return [
        _summary(g, username.lower())
        for g in reversed(data["games"])
        if g.get("rules") == "chess" and g.get("pgn")
    ]


def _summary(game: dict, username: str) -> dict:
    color = "white" if game["white"]["username"].lower() == username else "black"
    result = game[color]["result"]
    return {
        "url": game["url"],
        "pgn": game["pgn"],
        "white": game["white"]["username"],
        "black": game["black"]["username"],
        "white_elo": game["white"]["rating"],
        "black_elo": game["black"]["rating"],
        "color": color,
        "result": "win" if result == "win" else "draw" if result in DRAWS else "loss",
        "time_class": game["time_class"],
        "end_time": game["end_time"],
    }
