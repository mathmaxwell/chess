import json

import httpx
import pytest

from humanchess import lichess
from humanchess.errors import LichessError

GAME = {
    "id": "abc", "speed": "blitz", "createdAt": 1764979200000, "lastMoveAt": 1764979260000,
    "moves": "e4 e5", "pgn": "1. e4 e5 *", "winner": "black",
    "players": {"white": {"aiLevel": 3}, "black": {"user": {"id": "erik", "name": "Erik"}, "rating": 1500}},
}


def test_history(monkeypatch):
    def get(path, *_, **params):
        body = {"createdAt": 1759536000000} if path == "/api/user/Erik" else GAME
        return httpx.Response(200, text=json.dumps(body))
    monkeypatch.setattr(lichess, "_get", get)
    assert lichess.list_months("Erik") == ["2025/12", "2025/11", "2025/10"]
    game = lichess.list_games("Erik", 2025, 12)[0]
    assert (game["color"], game["result"], game["white"]) == ("black", "win", "Stockfish, уровень 3")
    assert game["white_elo"] is None


def test_unexpected_format_is_reported(monkeypatch):
    def get(url, headers, **_):
        assert headers["Accept"] == "application/x-ndjson"  # ровно один формат
        return httpx.Response(200, text="[Event]", headers={"content-type": "application/x-chess-pgn"})
    monkeypatch.setattr(lichess.httpx, "get", get)
    with pytest.raises(LichessError):
        lichess.list_months("erik")
