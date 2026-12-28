"""Запуск: uvicorn humanchess.api:app"""

import json
import logging
import os
import secrets
from functools import lru_cache
from pathlib import Path
from threading import BoundedSemaphore
from typing import Annotated

from dotenv import load_dotenv
from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from google.auth.exceptions import GoogleAuthError, TransportError
from google.auth.transport import requests as google_requests
from google.oauth2 import id_token
from pydantic import BaseModel, Field
from starlette.middleware.sessions import SessionMiddleware

load_dotenv()  # до импорта модулей, которые читают настройки

from . import lichess, lichess_login, play, users
from .analyzer import DEFAULT_ELO, analyze_game, parse_fen, parse_pgn, predict_position
from .errors import LichessError, LoginError
from .model import HumanModel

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


users.init()
get_model()  # загружаем при старте, чтобы первый запрос не ждал


# --- Ходы -------------------------------------------------------------------

def session_user(request: Request) -> dict | None:
    return users.get(request.session.get("user", ""))


def no_help_while_playing(user: Annotated[dict | None, Depends(session_user)]) -> None:
    """Правила Lichess запрещают любую помощь во время партии."""
    token = user and users.token_of(user)
    if token and play.is_playing(user["id"], token):
        raise HTTPException(423, "Во время партии на Lichess подсказки и разбор отключены")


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


@app.post("/move", dependencies=[Depends(no_help_while_playing)])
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


@app.post("/analyze", dependencies=[Depends(no_help_while_playing)])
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


def current_user(user: Annotated[dict | None, Depends(session_user)]) -> dict:
    if user is None:
        raise HTTPException(401, "Сначала войдите")
    return user


User = Annotated[dict, Depends(current_user)]


def _profile(user: dict) -> dict:
    return {
        "name": user["name"],
        "email": user["email"],
        "lichess": user["lichess"],
        "can_play": users.token_of(user) is not None,
    }


@app.get("/api/config")
def config():
    return {"google_client_id": os.environ.get("GOOGLE_CLIENT_ID") or None}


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


@app.get("/auth/lichess", include_in_schema=False)
def lichess_start(request: Request, play: bool = False):
    if play and not users.can_store_token():
        raise HTTPException(503, "Для игры нужен SESSION_SECRET (см. README)")
    base = lichess_login.base_url()
    if str(request.base_url).split("://")[1].rstrip("/") != base.split("://")[1]:
        # Cookie должна быть на том же адресе, куда Lichess вернёт пользователя.
        if "retry" in request.query_params:
            raise HTTPException(500, "BASE_URL не совпадает с адресом сайта")
        return RedirectResponse(f"{base}/auth/lichess?retry=1&play={int(play)}", 303)
    url, request.session["lichess_login"] = lichess_login.start(play)
    return RedirectResponse(url, 303)


@app.get(lichess_login.CALLBACK_PATH, include_in_schema=False)
def lichess_callback(request: Request, code: str = "", state: str = "", error: str = ""):
    saved = request.session.pop("lichess_login", None)
    if error or not code:
        return RedirectResponse("/?login=cancelled", 303)
    try:
        lichess_id, username, token = lichess_login.finish(code, state, saved)
    except LoginError as exc:
        log.warning("Вход через Lichess не удался: %s", exc)
        return RedirectResponse("/?login=failed", 303)

    # Уже вошли: подключаем аккаунт к этому профилю. Иначе ищем профиль или создаём новый.
    user = session_user(request) or users.find_by_lichess(lichess_id)
    if user:
        user_id = user["id"]
    else:
        user_id = f"lichess:{lichess_id}"
        users.save_login(user_id, "", username)
    users.link_lichess(user_id, username, lichess_id)
    if token:
        users.set_token(user_id, token)
    request.session["user"] = user_id
    return RedirectResponse("/", 303)


@app.post("/api/logout")
def logout(request: Request):
    request.session.clear()
    return {}


@app.get("/api/me")
def me(user: User):
    return _profile(user)


def linked_username(user: User) -> str:
    if not user["lichess"]:
        raise HTTPException(409, "Сначала подключите Lichess")
    return user["lichess"]


Username = Annotated[str, Depends(linked_username)]


@app.get("/api/months")
def months(username: Username):
    return lichess.list_months(username)


@app.get("/api/games/{year}/{month}")
def games(year: int, month: int, username: Username):
    if not (2000 <= year <= 2100 and 1 <= month <= 12):
        raise HTTPException(422, "Некорректный месяц")
    return lichess.list_games(username, year, month)


@app.exception_handler(LichessError)
def lichess_error(_: Request, exc: LichessError):
    return JSONResponse({"detail": str(exc)}, exc.status)


# --- Игра на Lichess --------------------------------------------------------

def play_token(user: User) -> str:
    token = users.token_of(user)
    if token is None:
        raise HTTPException(409, "Сначала разрешите игру через Lichess")
    return token


Token = Annotated[str, Depends(play_token)]


async def _stream(lines):
    """Строки NDJSON. Ошибка посреди потока приходит последней строкой."""
    try:
        async for line in lines:
            yield line + "\n"
    except LichessError as exc:
        yield json.dumps({"error": str(exc)}) + "\n"


@app.get("/api/play")
def ongoing_games(user: User, token: Token):
    return play.ongoing(user["id"], token, fresh=True)


@app.post("/api/play")
async def new_game(req: play.NewGame, user: User, token: Token):
    if req.kind == "friend" and not req.username:
        raise HTTPException(422, "Укажите ник соперника")
    if req.kind == "random" and req.minutes * 60 + req.increment * 40 < 480:
        raise HTTPException(422, "Со случайным соперником Lichess разрешает только рапид и классику")
    return StreamingResponse(_stream(play.new_game(user["id"], token, req)),
                             media_type="application/x-ndjson")


@app.delete("/api/play")
def disconnect_play(user: User, token: Token):
    users.set_token(user["id"], None)
    lichess_login.revoke(token)
    return {}


@app.get("/api/play/{game_id}")
async def watch_game(game_id: play.GameId, user: User, token: Token):
    return StreamingResponse(_stream(play.watch(user["id"], token, game_id)),
                             media_type="application/x-ndjson")


@app.post("/api/play/{game_id}/move/{uci}")
def play_move(game_id: play.GameId, uci: play.Uci, token: Token):
    play.move(token, game_id, uci)
    return {}


@app.post("/api/play/{game_id}/{action}")
def play_action(game_id: play.GameId, action: play.Action, token: Token):
    play.act(token, game_id, action)
    return {}


# --- Страница ---------------------------------------------------------------

@app.get("/", include_in_schema=False)
def index():
    return FileResponse(STATIC / "index.html")


app.mount("/static", StaticFiles(directory=STATIC), name="static")
