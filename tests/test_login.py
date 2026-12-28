import sqlite3
from urllib.parse import parse_qs, urlsplit

import fake_lichess
import pytest

from humanchess import api, users


def google(client, monkeypatch, sub="g1"):
    def verify(token, _request, audience):
        assert audience == "google-id"
        return {"sub": sub, "email": f"{sub}@example.com", "name": "Анна"}
    monkeypatch.setattr(api.id_token, "verify_oauth2_token", verify)
    assert client.post("/api/login", json={"credential": "x"}).status_code == 200


def lichess(client, play=False, code=None, state=None):
    query = parse_qs(urlsplit(client.get(f"/auth/lichess?play={int(play)}").headers["location"]).query)
    code = code or f"ok:{query.get('scope', [''])[0]}"
    r = client.get("/auth/lichess/callback", params={"code": code, "state": state or query["state"][0]})
    return r.headers["location"]


def test_requires_login(client):
    for path in ("/api/me", "/api/months", "/api/games/2025/12", "/api/play", "/api/play/game0000"):
        assert client.get(path).status_code == 401
    assert client.post("/api/play/game0000/move/e2e4").status_code == 401


def test_fake_google_token_rejected(client):
    assert client.post("/api/login", json={"credential": "a.b.c"}).status_code == 401


def test_google_disabled_without_client_id(client, monkeypatch):
    monkeypatch.delenv("GOOGLE_CLIENT_ID")
    assert client.post("/api/login", json={"credential": "x"}).status_code == 503


def test_login_without_play_keeps_no_token(client):
    assert lichess(client) == "/"
    me = client.get("/api/me").json()
    assert me["lichess"] == "Erik" and not me["can_play"]
    assert not fake_lichess.tokens  # ключ отозван
    assert client.get("/api/play").status_code == 409


@pytest.mark.parametrize("bad", [{"code": "bad"}, {"state": "чужой"}])
def test_bad_answer_rejected(client, bad):
    assert lichess(client, **bad) == "/?login=failed"
    assert client.get("/api/me").status_code == 401


def test_cancelled_login(client):
    r = client.get("/auth/lichess/callback", params={"error": "access_denied"})
    assert r.headers["location"] == "/?login=cancelled"


def test_token_is_encrypted_and_can_be_revoked(client, monkeypatch):
    lichess(client, play=True)
    assert client.get("/api/me").json()["can_play"]
    user = users.get("lichess:erik")
    token = users.token_of(user)
    assert token in fake_lichess.tokens and token.encode() not in user["lichess_token"]
    monkeypatch.setenv("SESSION_SECRET", "another")
    assert users.token_of(user) is None
    monkeypatch.setenv("SESSION_SECRET", "test-secret")
    assert client.delete("/api/play").status_code == 200
    assert not client.get("/api/me").json()["can_play"] and not fake_lichess.tokens


def test_play_needs_session_secret(client, monkeypatch):
    monkeypatch.delenv("SESSION_SECRET")
    assert client.get("/auth/lichess?play=1").status_code == 503


def test_linked_account_opens_same_profile(client, monkeypatch):
    google(client, monkeypatch)
    lichess(client, play=True)
    client.post("/api/logout")
    lichess(client)  # простой вход открывает профиль Google и не теряет право играть
    me = client.get("/api/me").json()
    assert me["name"] == "Анна" and me["can_play"]


def test_account_moves_to_new_profile(client, monkeypatch):
    lichess(client, play=True)
    client.post("/api/logout")
    google(client, monkeypatch)
    lichess(client)
    old = users.get("lichess:erik")
    assert users.get("g1")["lichess"] == "Erik"
    assert old["lichess"] is None and old["lichess_token"] is None


@pytest.mark.parametrize("schema,row", [
    ("google_id TEXT PRIMARY KEY, email TEXT, name TEXT, chesscom TEXT", ("g1", "a@b.c", "Анна", "x")),
    ("id TEXT PRIMARY KEY, email TEXT, name TEXT, chesscom TEXT, chesscom_id TEXT, lichess TEXT, "
     "lichess_id TEXT", ("g1", "a@b.c", "Анна", "x", None, "Erik", "erik")),
])
def test_old_databases_are_upgraded(client, schema, row):
    with sqlite3.connect(api.os.environ["DATABASE_PATH"]) as db:
        db.execute("DROP TABLE users")
        db.execute(f"CREATE TABLE users ({schema})")
        db.execute(f"INSERT INTO users VALUES ({','.join('?' * len(row))})", row)
    users.init()
    users.init()  # повторный запуск ничего не меняет
    user = users.get("g1")
    assert user["name"] == "Анна" and "chesscom" not in user
    assert user["lichess"] == ("Erik" if len(row) > 4 else None)
