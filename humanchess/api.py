"""Запуск: uvicorn humanchess.api:app"""

import logging
import os
import secrets
from functools import lru_cache
from pathlib import Path
from threading import BoundedSemaphore
from typing import Annotated, Literal

from dotenv import load_dotenv
from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from google.auth.exceptions import GoogleAuthError, TransportError
from google.auth.transport import requests as google_requests
from google.oauth2 import id_token
from pydantic import BaseModel, Field
from starlette.middleware.sessions import SessionMiddleware

from . import chesscom, chesscom_login, lichess, lichess_login, oauth, users
from .analyzer import DEFAULT_ELO, analyze_game, parse_fen, parse_pgn, predict_position
from .errors import PlatformError
from .model import HumanModel

load_dotenv()

log = logging.getLogger("uvicorn.error")

MAX_PLIES = 600
STATIC = Path(__file__).parent / "static"
STOCKFISH_SLOTS = BoundedSemaphore(2)

Platform = Literal["chesscom", "lichess"]
LOGINS = {"chesscom": chesscom_login, "lichess": lichess_login}
HISTORY = {"chesscom": chesscom, "lichess": lichess}

app = FastAPI(title="Human Chess")
app.add_middleware(
    SessionMiddleware,
    # Без SESSION_SECRET вход сбрасывается при каждом перезапуске сервера.
    secret_key=os.environ.get("SESSION_SECRET") or secrets.token_hex(32),
    max_age=30 * 24 * 3600,
    same_site="lax",
    https_only=os.environ.get("COOKIE_SECURE") == "1",
)


@lru_cache(maxsize=1)
def get_model() -> HumanModel:
    return HumanModel(os.environ.get("MAIA_MODEL", "maia3-5m"))


users.init()
get_model()  # загружаем при старте, чтобы первый запрос не ждал


# --- Ходы -------------------------------------------------------------------

class PositionRequest(BaseModel):
    fen: str = Field(max_length=100)
    moves: list[Annotated[str, Field(max_length=5)]] = Field([], max_length=MAX_PLIES)
    elo: int = Field(DEFAULT_ELO, ge=600, le=3000)
    opponent_elo: int | None = Field(None, ge=600, le=3000)
    top: int = Field(5, ge=1, le=20)


class GameRequest(BaseModel):
    pgn: str = Field(max_length=100_000)
    white_elo: int | None = Field(None, ge=600, le=3000)
    black_elo: int | None = Field(None, ge=600, le=3000)
    top: int = Field(3, ge=1, le=20)
    stockfish: bool = False


@app.post("/move")
def human_move(req: PositionRequest):
    """Вероятные ходы человека в позиции `fen` после ходов `moves` (UCI)."""
    try:
        board = parse_fen(req.fen)
        for uci in req.moves:
            board.push_uci(uci)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    return {"moves": predict_position(get_model(), board, req.elo,
                                      req.opponent_elo or req.elo, req.top)}


@app.post("/analyze")
def analyze(req: GameRequest):
    try:
        game = parse_pgn(req.pgn)
        if game.end().ply() - game.ply() > MAX_PLIES:
            raise ValueError("Слишком длинная партия")
        args = (get_model(), game, req.white_elo, req.black_elo, req.top)
        if not req.stockfish:
            return analyze_game(*args)
        with STOCKFISH_SLOTS:
            return analyze_game(*args, stockfish=True)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(503, str(exc)) from exc


# --- Вход и профиль ---------------------------------------------------------

class Login(BaseModel):
    credential: str = Field(max_length=5000)


class ChesscomLink(BaseModel):
    username: str = Field(max_length=50)


def current_user(request: Request) -> dict:
    user = users.get(request.session.get("user", ""))
    if user is None:
        raise HTTPException(401, "Сначала войдите")
    return user


User = Annotated[dict, Depends(current_user)]


def _profile(user: dict) -> dict:
    return {
        "name": user["name"],
        "email": user["email"],
        "chesscom": user["chesscom"],
        "chesscom_verified": user["chesscom_id"] is not None,
        "lichess": user["lichess"],
    }


@app.get("/api/config")
def config():
    return {
        "google_client_id": os.environ.get("GOOGLE_CLIENT_ID") or None,
        "logins": [name for name, login in LOGINS.items() if login.client_id()],
    }


@app.post("/api/login")
def login(req: Login, request: Request):
    client_id = os.environ.get("GOOGLE_CLIENT_ID")
    if not client_id:  # иначе библиотека не проверит, для кого выпущен токен
        raise HTTPException(503, "Вход через Google не настроен")
    try:
        info = id_token.verify_oauth2_token(req.credential, google_requests.Request(), client_id)
    except TransportError as exc:
        raise HTTPException(503, "Google не отвечает, попробуйте позже") from exc
    except (ValueError, GoogleAuthError) as exc:
        raise HTTPException(401, "Google не подтвердил вход") from exc
    email = info.get("email", "")
    users.save_login(info["sub"], email, info.get("name") or email)
    request.session["user"] = info["sub"]
    return _profile(users.get(info["sub"]))


@app.get("/auth/{platform}", include_in_schema=False)
def platform_start(platform: Platform, request: Request):
    login = LOGINS[platform]
    if not login.client_id():
        raise HTTPException(503, "Этот вход не настроен")
    base = oauth.base_url()
    if str(request.base_url).split("://")[1].rstrip("/") != base.split("://")[1]:
        # Cookie должна быть на том же адресе, куда площадка вернёт пользователя.
        if "retry" in request.query_params:
            raise HTTPException(500, "BASE_URL не совпадает с адресом сайта")
        return RedirectResponse(f"{base}/auth/{platform}?retry=1", 303)
    url, request.session[f"{platform}_login"] = login.start()
    return RedirectResponse(url, 303)


@app.get("/auth/{platform}/callback", include_in_schema=False)
def platform_callback(
    platform: Platform, request: Request, code: str = "", state: str = "", error: str = ""
):
    saved = request.session.pop(f"{platform}_login", None)
    if error or not code:
        return RedirectResponse(f"/?platform={platform}&login=cancelled", 303)
    try:
        account_id, username = LOGINS[platform].finish(code, state, saved)
    except oauth.LoginError as exc:
        log.warning("Вход через %s не удался: %s", platform, exc)
        return RedirectResponse(f"/?platform={platform}&login=failed", 303)

    # Уже вошли: подключаем аккаунт к этому профилю. Иначе ищем профиль или создаём новый.
    user = users.get(request.session.get("user", "")) or users.find(platform, account_id)
    if user:
        user_id = user["id"]
    else:
        user_id = f"{platform}:{account_id}"
        users.save_login(user_id, "", username)
    users.link(user_id, platform, username, account_id)
    request.session["user"] = user_id
    return RedirectResponse(f"/?platform={platform}", 303)


@app.post("/api/logout")
def logout(request: Request):
    request.session.clear()
    return {}


@app.get("/api/me")
def me(user: User):
    return _profile(user)


@app.put("/api/me/chesscom")
def link_chesscom(req: ChesscomLink, user: User):
    username = chesscom.find_player(req.username.strip())
    users.link(user["id"], "chesscom", username)
    return _profile(users.get(user["id"]))


def linked_username(platform: Platform, user: User) -> str:
    if not user[platform]:
        raise HTTPException(409, "Сначала подключите аккаунт")
    return user[platform]


Username = Annotated[str, Depends(linked_username)]


@app.get("/api/{platform}/months")
def months(platform: Platform, username: Username):
    return HISTORY[platform].list_months(username)


@app.get("/api/{platform}/games/{year}/{month}")
def games(platform: Platform, year: int, month: int, username: Username):
    if not (2000 <= year <= 2100 and 1 <= month <= 12):
        raise HTTPException(422, "Некорректный месяц")
    return HISTORY[platform].list_games(username, year, month)


@app.exception_handler(PlatformError)
def platform_error(_: Request, exc: PlatformError):
    return JSONResponse({"detail": str(exc)}, exc.status)


# --- Страница ---------------------------------------------------------------

@app.get("/", include_in_schema=False)
def index():
    return FileResponse(STATIC / "index.html")


app.mount("/static", StaticFiles(directory=STATIC), name="static")
