"""Пользователи: храним только то, что нужно для профиля.

google_id содержит ID аккаунта Google либо «chesscom:<ID>» для входа через Chess.com.
"""

import os
import sqlite3
from contextlib import closing

SCHEMA = """CREATE TABLE IF NOT EXISTS users (
    google_id TEXT PRIMARY KEY,
    email TEXT NOT NULL,
    name TEXT NOT NULL,
    chesscom TEXT
)"""


def _connect() -> sqlite3.Connection:
    db = sqlite3.connect(os.environ.get("DATABASE_PATH", "humanchess.db"))
    db.row_factory = sqlite3.Row
    db.execute(SCHEMA)
    return db


def save_login(google_id: str, email: str, name: str) -> None:
    with closing(_connect()) as db, db:
        db.execute(
            "INSERT INTO users (google_id, email, name) VALUES (?, ?, ?) "
            "ON CONFLICT (google_id) DO UPDATE SET email = excluded.email, name = excluded.name",
            (google_id, email, name),
        )


def get(google_id: str) -> dict | None:
    with closing(_connect()) as db:
        row = db.execute("SELECT * FROM users WHERE google_id = ?", (google_id,)).fetchone()
    return dict(row) if row else None


def set_chesscom(google_id: str, username: str) -> None:
    with closing(_connect()) as db, db:
        db.execute("UPDATE users SET chesscom = ? WHERE google_id = ?", (username, google_id))
