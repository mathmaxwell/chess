"""Запуск: uvicorn humanchess.api:app"""

import os
from functools import lru_cache

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field

from .analyzer import DEFAULT_ELO, analyze_game, parse_fen, parse_pgn, predict_position
from .model import HumanModel

MAX_PLIES = 600

app = FastAPI(title="Human Chess")


@lru_cache(maxsize=1)
def get_model() -> HumanModel:
    return HumanModel(os.environ.get("MAIA_MODEL", "maia3-5m"))


get_model()  # загружаем при старте, чтобы первый запрос не ждал


class PositionRequest(BaseModel):
    fen: str = Field(max_length=100)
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
    try:
        board = parse_fen(req.fen)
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
        return analyze_game(get_model(), game, req.white_elo, req.black_elo,
                            req.top, req.stockfish)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(503, str(exc)) from exc
