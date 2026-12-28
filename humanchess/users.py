"""Пользователи: храним только то, что нужно для профиля."""

import os
import sqlite3
from contextlib import closing

# id: ID аккаунта Google либо «chesscom:<ID>» / «lichess:<ID>», если первый вход был оттуда.
# <площадка>_id заполнен, только если аккаунт подтверждён входом, а не введён вручную.
SCHEMA = """CREATE TABLE IF NOT EXISTS users (
    id TEXT PRIMARY KEY,
    email TEXT NOT NULL,
    name TEXT NOT NULL,
    chesscom TEXT,
    chesscom_id TEXT UNIQUE,
    lichess TEXT,
    lichess_id TEXT UNIQUE
)"""
PLATFORMS = ("chesscom", "lichess")


def _connect() -> sqlite3.Connection:
    db = sqlite3.connect(os.environ.get("DATABASE_PATH", "humanchess.db"))
    db.row_factory = sqlite3.Row
    return db


def init() -> None:
    """Создаёт базу или обновляет старую, где были только Google и ник Chess.com."""
    with closing(_connect()) as db, db:
        db.execute("BEGIN IMMEDIATE")
        columns = {row["name"] for row in db.execute("PRAGMA table_info(users)")}
        if "google_id" in columns:
            db.execute("ALTER TABLE users RENAME TO users_old")
            db.execute(SCHEMA)
            db.execute("INSERT INTO users (id, email, name, chesscom) "
                       "SELECT google_id, email, name, chesscom FROM users_old")
            db.execute("DROP TABLE users_old")
        db.execute(SCHEMA)


def save_login(user_id: str, email: str, name: str) -> None:
    with closing(_connect()) as db, db:
        db.execute(
            "INSERT INTO users (id, email, name) VALUES (?, ?, ?) "
            "ON CONFLICT (id) DO UPDATE SET email = excluded.email, name = excluded.name",
            (user_id, email, name),
        )


def _one(where: str, value: str) -> dict | None:
    with closing(_connect()) as db:
        row = db.execute(f"SELECT * FROM users WHERE {where} = ?", (value,)).fetchone()
    return dict(row) if row else None


def get(user_id: str) -> dict | None:
    return _one("id", user_id)


def find(platform: str, account_id: str) -> dict | None:
    """Профиль, к которому подключён этот аккаунт площадки."""
    assert platform in PLATFORMS
    return _one(f"{platform}_id", account_id)


def link(user_id: str, platform: str, username: str, account_id: str | None = None) -> None:
    """Подключает аккаунт площадки к профилю и отключает его от остальных."""
    assert platform in PLATFORMS
    with closing(_connect()) as db, db:
        db.execute(f"UPDATE users SET {platform} = NULL, {platform}_id = NULL "
                   f"WHERE {platform}_id = ? AND id != ?", (account_id, user_id))
        db.execute(f"UPDATE users SET {platform} = ?, {platform}_id = ? WHERE id = ?",
                   (username, account_id, user_id))
