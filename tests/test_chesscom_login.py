import hashlib
import time
from urllib.parse import parse_qs, urlsplit

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient

from humanchess import api, chesscom_login, users

KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
OTHER_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)


@pytest.fixture
def client(monkeypatch, tmp_path):
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "test.db"))
    monkeypatch.setenv("GOOGLE_CLIENT_ID", "google-id")
    monkeypatch.setenv("CHESSCOM_CLIENT_ID", "chess-id")
    monkeypatch.setenv("CHESSCOM_CLIENT_SECRET", "chess-secret")
    monkeypatch.setenv("BASE_URL", "http://testserver")
    monkeypatch.setattr(chesscom_login, "_signing_key", lambda token: KEY.public_key())
    users.init()
    return TestClient(api.app, follow_redirects=False)


def sign_in(client, monkeypatch, key=KEY, state=None, **claims):
    url = client.get("/auth/chesscom").headers["location"]
    query = {k: v[0] for k, v in parse_qs(urlsplit(url).query).items()}
    assert query["redirect_uri"] == "http://testserver/auth/chesscom/callback"

    def post(url, data, **_):
        assert data["client_secret"] == "chess-secret" and data["code"] == "code"
        assert jwt.utils.base64url_encode(
            hashlib.sha256(data["code_verifier"].encode()).digest()
        ).decode() == query["code_challenge"]
        now = int(time.time())
        payload = {"iss": "https://oauth.chess.com", "aud": "chess-id", "sub": "42",
                   "iat": now, "exp": now + 60, "nonce": query["nonce"],
                   "preferred_username": "erik"} | claims
        token = jwt.encode(payload, key, algorithm="RS256")
        return httpx.Response(200, json={"id_token": token}, request=httpx.Request("POST", url))
    monkeypatch.setattr(chesscom_login.httpx, "post", post)
    return client.get("/auth/chesscom/callback",
                      params={"code": "code", "state": state or query["state"]}).headers["location"]


def test_sign_in(client, monkeypatch):
    assert sign_in(client, monkeypatch) == "/?platform=chesscom"
    me = client.get("/api/me").json()
    assert me["chesscom"] == "erik" and me["chesscom_verified"]


def test_links_to_google_profile(client, monkeypatch):
    monkeypatch.setattr(api.id_token, "verify_oauth2_token",
                        lambda *_: {"sub": "g1", "email": "a@example.com", "name": "Анна"})
    client.post("/api/login", json={"credential": "x"})
    assert sign_in(client, monkeypatch) == "/?platform=chesscom"
    me = client.get("/api/me").json()
    assert me["name"] == "Анна" and me["chesscom"] == "erik" and me["chesscom_verified"]


@pytest.mark.parametrize("bad", [
    {"state": "чужой"}, {"nonce": "x"}, {"aud": "another-app"}, {"exp": 1},
    {"iss": "https://evil.example"}, {"key": OTHER_KEY},
])
def test_rejects_forged_answer(client, monkeypatch, bad):
    assert sign_in(client, monkeypatch, **bad) == "/?platform=chesscom&login=failed"
    assert client.get("/api/me").status_code == 401


def test_callback_without_start_and_cancel(client):
    r = client.get("/auth/chesscom/callback", params={"code": "c", "state": "s"})
    assert r.headers["location"] == "/?platform=chesscom&login=failed"
    r = client.get("/auth/chesscom/callback", params={"error": "access_denied"})
    assert r.headers["location"] == "/?platform=chesscom&login=cancelled"


def test_disabled_without_client_id(client, monkeypatch):
    monkeypatch.delenv("CHESSCOM_CLIENT_ID")
    assert client.get("/auth/chesscom").status_code == 503
    assert client.get("/api/config").json()["logins"] == ["lichess"]
