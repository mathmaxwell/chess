"""Пользователи: храним только то, что нужно для профиля и игры."""

import base64
import hashlib
import os
import sqlite3
from contextlib import closing

from cryptography.fernet import Fernet, InvalidToken

# id: ID аккаунта Google либо «lichess:<ID>», если первый вход был через Lichess.
# lichess_token: ключ для игры, зашифрован. Есть, только если пользователь разрешил игру.
SCHEMA = """CREATE TABLE IF NOT EXISTS users (
    id TEXT PRIMARY KEY,
    email TEXT NOT NULL,
    name TEXT NOT NULL,
    lichess TEXT,
    lichess_id TEXT UNIQUE,
    lichess_token BLOB
)"""


def _connect() -> sqlite3.Connection:
    db = sqlite3.connect(os.environ.get("DATABASE_PATH", "humanchess.db"))
    db.row_factory = sqlite3.Row
    return db


def init() -> None:
    """Создаёт базу или переносит профили из прежних версий."""
    with closing(_connect()) as db, db:
        db.execute("BEGIN IMMEDIATE")
        old = {row["name"] for row in db.execute("PRAGMA table_info(users)")}
        if old and "lichess_token" not in old:
            user_id = "google_id" if "google_id" in old else "id"
            lichess = "lichess, lichess_id" if "lichess" in old else "NULL, NULL"
            db.execute("ALTER TABLE users RENAME TO users_old")
            db.execute(SCHEMA)
            db.execute("INSERT INTO users (id, email, name, lichess, lichess_id) "
                       f"SELECT {user_id}, email, name, {lichess} FROM users_old")
            db.execute("DROP TABLE users_old")
        db.execute(SCHEMA)


def _run(sql: str, *values) -> None:
    with closing(_connect()) as db, db:
        db.execute(sql, values)


def _one(sql: str, value: str) -> dict | None:
    with closing(_connect()) as db:
        row = db.execute(sql, (value,)).fetchone()
    return dict(row) if row else None


def save_login(user_id: str, email: str, name: str) -> None:
    _run("INSERT INTO users (id, email, name) VALUES (?, ?, ?) "
         "ON CONFLICT (id) DO UPDATE SET email = excluded.email, name = excluded.name",
         user_id, email, name)


def get(user_id: str) -> dict | None:
    return _one("SELECT * FROM users WHERE id = ?", user_id)


def find_by_lichess(lichess_id: str) -> dict | None:
    return _one("SELECT * FROM users WHERE lichess_id = ?", lichess_id)


def link_lichess(user_id: str, username: str, lichess_id: str) -> None:
    """Подключает аккаунт Lichess к профилю и отключает его от остальных."""
    clear = "UPDATE users SET lichess = NULL, lichess_id = NULL, lichess_token = NULL "
    with closing(_connect()) as db, db:
        db.execute(clear + "WHERE lichess_id = ? AND id != ?", (lichess_id, user_id))
        # Ключ от другого аккаунта больше не подходит.
        db.execute(clear + "WHERE id = ? AND lichess_id != ?", (user_id, lichess_id))
        db.execute("UPDATE users SET lichess = ?, lichess_id = ? WHERE id = ?",
                   (username, lichess_id, user_id))


def _cipher() -> Fernet | None:
    secret = os.environ.get("SESSION_SECRET")
    if not secret:
        return None
    key = hashlib.sha256(b"lichess-token:" + secret.encode()).digest()
    return Fernet(base64.urlsafe_b64encode(key))


def can_store_token() -> bool:
    return _cipher() is not None


def set_token(user_id: str, token: str | None) -> None:
    value = _cipher().encrypt(token.encode()) if token else None
    _run("UPDATE users SET lichess_token = ? WHERE id = ?", value, user_id)


def token_of(user: dict) -> str | None:
    cipher = _cipher()
    if not cipher or not user["lichess_token"]:
        return None
    try:
        return cipher.decrypt(user["lichess_token"]).decode()
    except InvalidToken:  # сменили SESSION_SECRET
        return None
