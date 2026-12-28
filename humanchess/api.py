"""Запуск: uvicorn humanchess.api:app"""

import logging
import os
import secrets
from functools import lru_cache
from pathlib import Path
from threading import BoundedSemaphore
from typing import Annotated

from dotenv import load_dotenv
from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from google.auth.exceptions import GoogleAuthError, TransportError
from google.auth.transport import requests as google_requests
from google.oauth2 import id_token
from pydantic import BaseModel, Field
from starlette.middleware.sessions import SessionMiddleware

from . import chesscom, chesscom_login, users
from .analyzer import DEFAULT_ELO, analyze_game, parse_fen, parse_pgn, predict_position
from .model import HumanModel

load_dotenv()

log = logging.getLogger("uvicorn.error")

MAX_PLIES = 600
STATIC = Path(__file__).parent / "static"
STOCKFISH_SLOTS = BoundedSemaphore(2)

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
        raise HTTPException(401, "Сначала войдите через Google")
    return user


User = Annotated[dict, Depends(current_user)]


def _profile(user: dict) -> dict:
    return {
        "name": user["name"],
        "email": user["email"],
        "chesscom": user["chesscom"],
        "via_chesscom": user["google_id"].startswith("chesscom:"),
    }


@app.get("/api/config")
def config():
    return {
        "google_client_id": os.environ.get("GOOGLE_CLIENT_ID") or None,
        "chesscom_login": chesscom_login.client_id() is not None,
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


@app.get("/auth/chesscom", include_in_schema=False)
def chesscom_start(request: Request):
    if not chesscom_login.client_id():
        raise HTTPException(503, "Вход через Chess.com не настроен")
    base = chesscom_login.base_url()
    if str(request.base_url).split("://")[1].rstrip("/") != base.split("://")[1]:
        # Cookie должна быть на том же адресе, куда вернёт Chess.com.
        if "retry" in request.query_params:
            raise HTTPException(500, "BASE_URL не совпадает с адресом сайта")
        return RedirectResponse(f"{base}/auth/chesscom?retry=1", 303)
    url, request.session["chesscom_login"] = chesscom_login.start()
    return RedirectResponse(url, 303)


@app.get(chesscom_login.CALLBACK_PATH, include_in_schema=False)
def chesscom_callback(request: Request, code: str = "", state: str = "", error: str = ""):
    saved = request.session.pop("chesscom_login", None)
    if error or not code:
        return RedirectResponse("/?login=cancelled", 303)
    try:
        account_id, username = chesscom_login.finish(code, state, saved)
    except chesscom_login.LoginError as exc:
        log.warning("Вход через Chess.com не удался: %s", exc)
        return RedirectResponse("/?login=failed", 303)

    current = users.get(request.session.get("user", ""))
    if current and not current["google_id"].startswith("chesscom:"):
        user_id = current["google_id"]  # вошли через Google: привязываем ник к этому профилю
    else:
        user_id = f"chesscom:{account_id}"
        users.save_login(user_id, "", username)
    users.set_chesscom(user_id, username)
    request.session["user"] = user_id
    return RedirectResponse("/", 303)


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
    users.set_chesscom(user["google_id"], username)
    return _profile(user | {"chesscom": username})


def linked_username(user: User) -> str:
    if not user["chesscom"]:
        raise HTTPException(409, "Сначала укажите ник Chess.com")
    return user["chesscom"]


Username = Annotated[str, Depends(linked_username)]


@app.get("/api/months")
def months(username: Username):
    return chesscom.list_months(username)


@app.get("/api/games/{year}/{month}")
def games(year: int, month: int, username: Username):
    if not (2000 <= year <= 2100 and 1 <= month <= 12):
        raise HTTPException(422, "Некорректный месяц")
    return chesscom.list_games(username, year, month)


@app.exception_handler(chesscom.ChesscomError)
def chesscom_error(_: Request, exc: chesscom.ChesscomError):
    return JSONResponse({"detail": str(exc)}, exc.status)


# --- Страница ---------------------------------------------------------------

@app.get("/", include_in_schema=False)
def index():
    return FileResponse(STATIC / "index.html")


app.mount("/static", StaticFiles(directory=STATIC), name="static")
