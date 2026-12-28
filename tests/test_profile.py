import pytest
from fastapi.testclient import TestClient

from humanchess import api, chesscom, users
from humanchess.errors import PlatformError


def raw_game(**extra):
    return {
        "url": "https://www.chess.com/game/live/1", "pgn": "1. e4 e5 *", "rules": "chess",
        "time_class": "blitz", "end_time": 1,
        "white": {"username": "Anna", "rating": 1200, "result": "win"},
        "black": {"username": "Boris", "rating": 1250, "result": "resigned"},
    } | extra


@pytest.fixture
def client(monkeypatch, tmp_path):
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "test.db"))
    monkeypatch.setenv("GOOGLE_CLIENT_ID", "client-id")
    users.init()
    return TestClient(api.app)


@pytest.fixture
def logged_in(client, monkeypatch):
    def verify(token, _request, audience):
        assert audience == "client-id"
        return {"sub": token, "email": f"{token}@example.com", "name": token}
    monkeypatch.setattr(api.id_token, "verify_oauth2_token", verify)
    assert client.post("/api/login", json={"credential": "anna"}).status_code == 200
    return client


@pytest.fixture
def chesscom_api(monkeypatch):
    pages = {
        "boris": {"username": "boris"},
        "boris/games/archives": {"archives": ["https://x/2025/11", "https://x/2025/12"]},
        "boris/games/2025/12": {"games": [raw_game(), raw_game(rules="chess960")]},
    }

    def get(path):
        if path not in pages:
            raise PlatformError("нет", 404)
        return pages[path]
    monkeypatch.setattr(chesscom, "_get", get)


def test_requires_login(client):
    for path in ("/api/me", "/api/chesscom/months", "/api/chesscom/games/2025/12"):
        assert client.get(path).status_code == 401
    assert client.put("/api/me/chesscom", json={"username": "boris"}).status_code == 401


def test_fake_google_token_rejected(client):
    assert client.post("/api/login", json={"credential": "a.b.c"}).status_code == 401
    assert client.get("/api/me").status_code == 401


def test_login_disabled_without_client_id(client, monkeypatch):
    monkeypatch.delenv("GOOGLE_CLIENT_ID")
    assert client.post("/api/login", json={"credential": "x"}).status_code == 503


def test_profile_and_history(logged_in, chesscom_api):
    c = logged_in
    assert c.get("/api/chesscom/months").status_code == 409
    assert c.put("/api/me/chesscom", json={"username": "Boris"}).json()["chesscom"] == "boris"
    assert c.get("/api/chesscom/months").json() == ["2025/12", "2025/11"]
    games = c.get("/api/chesscom/games/2025/12").json()
    assert len(games) == 1  # Chess960 пропущен
    assert games[0]["color"] == "black" and games[0]["result"] == "loss"

    c.post("/api/login", json={"credential": "anna"})  # повторный вход не теряет ник
    assert c.get("/api/me").json()["chesscom"] == "boris"
    c.post("/api/login", json={"credential": "vera"})  # другой человек видит своё
    assert c.get("/api/me").json()["chesscom"] is None
    c.post("/api/logout")
    assert c.get("/api/me").status_code == 401


@pytest.mark.parametrize("name,status", [("nobody", 404), ("../x", 422), ("a/b", 422)])
def test_bad_username(logged_in, chesscom_api, name, status):
    assert logged_in.put("/api/me/chesscom", json={"username": name}).status_code == status


def test_move_after_history(client):
    start = "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1"
    ok = client.post("/move", json={"fen": start, "moves": ["e2e4"]}).json()["moves"]
    assert ok[0]["uci"] in ("e7e5", "c7c5")
    assert client.post("/move", json={"fen": start, "moves": ["e2e5"]}).status_code == 422
