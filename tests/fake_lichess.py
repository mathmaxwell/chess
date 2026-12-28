"""Поддельный Lichess для тестов: вход, партия с компьютером, поиск и вызов.

Можно запустить отдельно: uvicorn fake_lichess:app --app-dir tests --port 8899,
а сайт с LICHESS_HOST=http://localhost:8899.
"""

import asyncio
import json
import time
from urllib.parse import parse_qsl

import chess
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse, RedirectResponse, StreamingResponse

app = FastAPI()
games: dict[str, dict] = {}
tokens: dict[str, str] = {}  # ключ -> права
cancelled: list[str] = []
START = 600_000


def auth(request: Request, play: bool = True):
    scope = tokens.get(request.headers.get("authorization", "").removeprefix("Bearer "))
    if scope is None:
        raise HTTPException(401)
    if play and "board:play" not in scope:
        raise HTTPException(403)


async def form_of(request: Request) -> dict:
    return dict(parse_qsl((await request.body()).decode()))


def create(speed="rapid", opponent=None) -> str:
    game_id = f"game{len(games):04d}"
    games[game_id] = {
        "board": chess.Board(), "status": "started", "winner": None, "draw": None, "speed": speed,
        "opponent": opponent or {"id": "boris", "name": "Boris", "rating": 1600}, "version": 0,
    }
    return game_id


def state(game):
    moves = game["board"].move_stack
    data = {"type": "gameState", "moves": " ".join(m.uci() for m in moves), "wtime": START,
            "btime": START, "winc": 0, "binc": 0, "status": game["status"]}
    if game["winner"]:
        data["winner"] = game["winner"]
    if game["draw"]:
        data[game["draw"]] = True
    return data


def finish(game, status, winner=None):
    game.update(status=status, winner=winner)
    game["version"] += 1


@app.get("/oauth")
def oauth(redirect_uri: str, state: str, scope: str = ""):
    return RedirectResponse(f"{redirect_uri}?code=ok:{scope}&state={state}", 303)


@app.post("/api/token")
async def token(request: Request):
    form = await form_of(request)
    if not form["code"].startswith("ok:") or len(form["code_verifier"]) < 43:
        return JSONResponse({"error": "invalid_grant"}, 400)
    value = f"tok{len(tokens)}"
    tokens[value] = form["code"][3:]
    return {"access_token": value}


@app.delete("/api/token", status_code=204)
def revoke(request: Request):
    tokens.pop(request.headers["authorization"].removeprefix("Bearer "), None)


@app.get("/api/account")
def account(request: Request):
    auth(request, play=False)
    return {"id": "erik", "username": "Erik"}


@app.get("/api/user/{name}")
def user(name: str):
    return {"createdAt": int(time.time() * 1000)}


@app.get("/api/games/user/{name}")
def history(name: str):
    return StreamingResponse(iter(()), media_type="application/x-ndjson")


@app.get("/api/account/playing")
def playing(request: Request):
    auth(request)
    return {"nowPlaying": [
        {"gameId": i, "color": "white", "speed": g["speed"],
         "opponent": {"username": g["opponent"]["name"]}}
        for i, g in games.items() if g["status"] == "started"]}


@app.post("/api/challenge/ai", status_code=201)
async def ai(request: Request):
    auth(request)
    form = await form_of(request)
    assert form["clock.limit"] and form["clock.increment"] and form["color"]
    return {"id": create(opponent={"id": "", "name": "", "aiLevel": int(form["level"])})}


@app.post("/api/board/seek")
async def seek(request: Request):
    auth(request)
    form = await form_of(request)
    if float(form["time"]) * 60 + float(form["increment"]) * 40 < 480:
        return JSONResponse({"error": "Invalid time control"}, 400)

    async def stream():
        try:
            for _ in range(8):
                yield "\n"
                await asyncio.sleep(0.1)
            create()
        except (asyncio.CancelledError, GeneratorExit):
            cancelled.append("seek")
            raise
    return StreamingResponse(stream(), media_type="application/x-ndjson")


@app.post("/api/challenge/{name}")
async def challenge(name: str, request: Request):
    auth(request)
    if name == "nobody":
        return JSONResponse({"error": "No such user: nobody"}, 404)

    async def stream():
        accepted = name != "shy"
        game_id = create() if accepted else "declined"
        yield json.dumps({"id": game_id, "status": "created"}) + "\n\n"
        yield json.dumps({"done": "accepted" if accepted else "declined"}) + "\n"
    return StreamingResponse(stream(), media_type="application/x-ndjson")


@app.get("/api/board/game/stream/{game_id}")
async def watch(game_id: str, request: Request):
    auth(request)
    game = games[game_id]

    async def stream():
        yield json.dumps({
            "type": "gameFull", "id": game_id, "speed": game["speed"], "rated": False,
            "white": {"id": "erik", "name": "Erik", "rating": 1500}, "black": game["opponent"],
            "initialFen": "startpos", "state": state(game)}) + "\n"
        seen = game["version"]
        while game["status"] == "started":
            await asyncio.sleep(0.05)
            if game["version"] != seen:
                seen = game["version"]
                yield json.dumps(state(game)) + "\n"
            else:
                yield "\n"
    return StreamingResponse(stream(), media_type="application/x-ndjson")


async def reply(game):
    await asyncio.sleep(0.3)
    board = game["board"]
    if game["status"] == "started":
        board.push(sorted(board.legal_moves, key=lambda m: m.uci())[0])
        game["version"] += 1


@app.post("/api/board/game/{game_id}/move/{uci}")
async def move(game_id: str, uci: str, request: Request):
    auth(request)
    game = games[game_id]
    board = game["board"]
    parsed = chess.Move.from_uci(uci)
    if board.turn != chess.WHITE or parsed not in board.legal_moves:
        return JSONResponse({"error": "Not your turn, or game already over"}, 400)
    board.push(parsed)
    game["version"] += 1
    game["reply"] = asyncio.create_task(reply(game))
    return {"ok": True}


@app.post("/api/board/game/{game_id}/{action:path}")
def act(game_id: str, action: str, request: Request):
    auth(request)
    game = games[game_id]
    if action == "draw/yes":
        if game["draw"] == "bdraw":
            finish(game, "draw")
        else:
            game["draw"] = "wdraw"
            game["version"] += 1
    elif action == "draw/no":
        game["draw"] = None
        game["version"] += 1
    else:
        finish(game, "aborted" if action == "abort" else action, "black" if action == "resign" else None)
    return {"ok": True}


@app.post("/test/offer-draw/{game_id}")
def offer_draw(game_id: str):
    games[game_id]["draw"] = "bdraw"
    games[game_id]["version"] += 1
