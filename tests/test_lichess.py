import json
import sqlite3
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from fastapi.testclient import TestClient

from humanchess import api, lichess, lichess_login, users
from humanchess.errors import PlatformError

GAME = {
    "id": "abc", "speed": "blitz", "createdAt": 1764979200000, "lastMoveAt": 1764979260000,
    "moves": "e4 e5", "pgn": "1. e4 e5 *", "winner": "black",
    "players": {"white": {"aiLevel": 3}, "black": {"user": {"id": "erik", "name": "Erik"}, "rating": 1500}},
}


@pytest.fixture
def client(monkeypatch, tmp_path):
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "test.db"))
    monkeypatch.setenv("GOOGLE_CLIENT_ID", "google-id")
    monkeypatch.setenv("BASE_URL", "http://testserver")
    monkeypatch.setattr(api.id_token, "verify_oauth2_token",
                        lambda token, *_: {"sub": token, "email": "a@example.com", "name": "Анна"})
    users.init()
    return TestClient(api.app, follow_redirects=False)


@pytest.fixture
def server(monkeypatch):
    """Поддельный Lichess. Возвращает список полученных запросов."""
    seen = []

    def handle(request):
        seen.append((request.method, request.url.path))
        if request.url.path == "/api/account":
            assert request.headers["authorization"] == "Bearer tok"
            return httpx.Response(200, json={"id": "erik", "username": "Erik"})
        if request.method == "POST":
            form = parse_qs(request.content.decode())
            ok = form["code"] == ["good"] and len(form["code_verifier"][0]) >= 43
            return httpx.Response(200 if ok else 400, json={"access_token": "tok"} if ok else {})
        return httpx.Response(204)

    real = httpx.Client
    monkeypatch.setattr(lichess_login.httpx, "Client",
                        lambda **kw: real(transport=httpx.MockTransport(handle), **kw))
    return seen


def sign_in(client, code="good", state=None):
    query = parse_qs(urlsplit(client.get("/auth/lichess").headers["location"]).query)
    return client.get("/auth/lichess/callback",
                      params={"code": code, "state": state or query["state"][0]}).headers["location"]


def test_sign_in_and_token_is_revoked(client, server):
    assert sign_in(client) == "/?platform=lichess"
    assert client.get("/api/me").json()["lichess"] == "Erik"
    assert ("DELETE", "/api/token") in server


@pytest.mark.parametrize("bad", [{"code": "bad"}, {"state": "чужой"}])
def test_bad_answer_rejected(client, server, bad):
    assert sign_in(client, **bad) == "/?platform=lichess&login=failed"
    assert client.get("/api/me").status_code == 401


def test_linked_account_opens_same_profile(client, server):
    client.post("/api/login", json={"credential": "g1"})
    sign_in(client)
    client.post("/api/logout")
    sign_in(client)  # вход через Lichess открывает профиль, созданный через Google
    assert client.get("/api/me").json()["name"] == "Анна"


def test_account_moves_to_new_profile(client, server):
    sign_in(client)
    client.post("/api/logout")
    client.post("/api/login", json={"credential": "g1"})
    sign_in(client)
    assert users.get("g1")["lichess"] == "Erik" and users.get("lichess:erik")["lichess"] is None


def test_old_database_is_upgraded(client):
    users_db = api.os.environ["DATABASE_PATH"]
    with sqlite3.connect(users_db) as db:
        db.execute("DROP TABLE users")
        db.execute("CREATE TABLE users (google_id TEXT PRIMARY KEY, email TEXT NOT NULL, "
                   "name TEXT NOT NULL, chesscom TEXT)")
        db.execute("INSERT INTO users VALUES ('g1', 'a@example.com', 'Анна', 'erik')")
    users.init()
    users.init()  # повторный запуск ничего не меняет
    assert users.get("g1")["chesscom"] == "erik" and users.get("g1")["lichess"] is None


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
    with pytest.raises(PlatformError):
        lichess.list_months("erik")
