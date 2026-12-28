import asyncio
import json

import chess
import fake_lichess
import pytest
from test_login import lichess

from humanchess import play

GAME = {"kind": "computer", "minutes": 10, "increment": 0}
MOVE = {"fen": chess.STARTING_FEN}


@pytest.fixture
def player(client):
    lichess(client, play=True)
    return client


def start(client, **options):
    r = client.post("/api/play", json=GAME | options)
    assert r.status_code == 200, r.text
    return json.loads(r.text.strip().splitlines()[-1])


@pytest.mark.parametrize("options", [
    {"kind": "computer", "level": 2, "minutes": 3, "increment": 2},
    {"kind": "random"},
    {"kind": "friend", "username": "Boris"},
])
def test_start_game(player, options):
    game_id = start(player, **options)["game"]
    assert game_id in fake_lichess.games
    assert [g["id"] for g in player.get("/api/play").json()] == [game_id]


def test_friend_problems(player):
    assert "не принял" in start(player, kind="friend", username="shy")["error"]
    assert "No such user" in start(player, kind="friend", username="nobody")["error"]
    assert player.post("/api/play", json=GAME | {"kind": "friend"}).status_code == 422
    assert player.post("/api/play", json=GAME | {"kind": "friend", "username": "../x"}).status_code == 422


def test_fast_random_game_refused(player):
    r = player.post("/api/play", json=GAME | {"kind": "random", "minutes": 5})
    assert r.status_code == 422


def test_moves_and_result(player):
    game_id = start(player)["game"]
    assert player.post(f"/api/play/{game_id}/move/e2e4").status_code == 200
    r = player.post(f"/api/play/{game_id}/move/e2e4")
    assert r.status_code == 400 and "Not your turn" in r.json()["detail"]
    assert player.post(f"/api/play/{game_id}/resign").status_code == 200
    events = [json.loads(x) for x in player.get(f"/api/play/{game_id}").text.splitlines() if x]
    assert events[0]["type"] == "gameFull" and events[0]["state"]["status"] == "resign"


def test_no_help_during_game(player):
    """Подсказки и разбор закрыты, пока партия не кончится."""
    analyze = {"pgn": "1. e4 e5 *"}
    assert player.post("/move", json=MOVE).status_code == 200
    game_id = start(player)["game"]
    assert player.post("/move", json=MOVE).status_code == 423
    assert player.post("/analyze", json=analyze).status_code == 423
    player.post(f"/api/play/{game_id}/resign")
    player.get(f"/api/play/{game_id}")  # поток сообщает о конце партии
    assert player.post("/move", json=MOVE).status_code == 200
    assert player.post("/analyze", json=analyze).status_code == 200


def test_no_help_if_game_started_on_lichess(player):
    fake_lichess.create(speed="correspondence")
    assert player.post("/move", json=MOVE).status_code == 200
    play._ongoing.clear()
    fake_lichess.create(speed="blitz")
    assert player.post("/move", json=MOVE).status_code == 423


def test_revoked_token(player):
    fake_lichess.tokens.clear()
    r = player.get("/api/play")
    assert r.status_code == 409 and "заново" in r.json()["detail"]


@pytest.mark.parametrize("path", ["game0000/move/e2e9", "game0000/explode", "..%2Fx/resign", "short/resign"])
def test_bad_paths(player, path):
    assert player.post(f"/api/play/{path}").status_code in (404, 422)


def test_closing_page_cancels_search(client, fake_host):
    """Закрытое соединение должно отменить поиск, иначе Lichess начнёт ненужную партию."""
    fake_lichess.tokens["t"] = "board:play"

    async def search_and_leave():
        search = play.new_game("u", "t", play.NewGame(kind="random", minutes=10, increment=0))
        await anext(search)
        await search.aclose()
        await asyncio.sleep(1.2)
    asyncio.run(search_and_leave())
    assert fake_lichess.cancelled == ["seek"] and not fake_lichess.games
