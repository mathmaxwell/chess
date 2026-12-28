import chess
import pytest
from fastapi.testclient import TestClient
from maia3.uci import Maia3UCIEngine, parse_args

from humanchess.analyzer import analyze_game, parse_fen, parse_pgn
from humanchess.api import app, get_model

MATE = "1. e4 e5 2. Bc4 Nc6 3. Qh5 Nf6 4. Qxf7# 1-0"
client = TestClient(app)


@pytest.fixture(scope="module")
def model():
    return get_model()


@pytest.mark.parametrize("line", ["", "e2e4", "e2e4 e7e5 g1f3 b8c6 f1b5 a7a6 b5a4 g8f6 e1g1 f8e7"])
def test_matches_official_engine(model, line):
    """Наши вероятности совпадают с официальной реализацией, включая историю."""
    ref = Maia3UCIEngine(parse_args(["--model", "maia3-5m", "--use-uci-history", "--elo", "1500"]))
    ref.model = model._engine.model
    ref.cmd_position(f"position startpos moves {line}")
    expected = ref.score_moves()[1]
    board = chess.Board()
    for uci in line.split():
        board.push_uci(uci)
    ours = model.predict([(board, 1500, 1500)])[0]
    assert set(ours) == set(board.legal_moves)
    assert sum(ours.values()) == pytest.approx(1, abs=1e-4)
    for item in expected:
        assert ours[item["move"]] == pytest.approx(item["policy"], abs=1e-4)


def test_elo_changes_prediction(model):
    board = parse_pgn(MATE).end().parent.parent.board()  # угроза мата на f7
    weak, strong = model.predict([(board, 700, 700), (board, 2200, 2200)])
    assert weak[board.parse_san("Nf6")] > strong[board.parse_san("Nf6")]


def test_promotion_for_black(model):
    board = parse_fen("7k/8/8/8/8/8/p6K/8 b - - 0 1")
    assert next(iter(model.predict([(board, 1500, 1500)])[0])).uci() == "a2a1q"


def test_analyze_with_stockfish(model):
    moves = analyze_game(model, parse_pgn(MATE), stockfish=True)["moves"]
    assert len(moves) == 7
    assert moves[5]["played"] == "Nf6" and moves[5]["mark"] == "зевок"
    assert moves[6]["best_move"] == "Qxf7#" and moves[6]["mark"] is None


def test_api():
    r = client.post("/move", json={"fen": chess.STARTING_FEN, "elo": 1200, "top": 2})
    assert r.status_code == 200 and len(r.json()["moves"]) == 2
    assert client.post("/analyze", json={"pgn": MATE}).status_code == 200


@pytest.mark.parametrize("path,body", [
    ("/move", {"fen": "мусор"}),
    ("/move", {"fen": "8/8/8/8/8/8/8/8 w - - 0 1"}),
    ("/analyze", {"pgn": ""}),
    ("/analyze", {"pgn": "привет"}),
    ("/analyze", {"pgn": "1. e4 e5 2. Ke4 *"}),
    ("/analyze", {"pgn": "<html>) f(x) </html>"}),
])
def test_bad_input(path, body):
    assert client.post(path, json=body).status_code == 422


def test_move_after_history():
    ok = client.post("/move", json={"fen": chess.STARTING_FEN, "moves": ["e2e4"]}).json()["moves"]
    assert ok[0]["uci"] in ("e7e5", "c7c5")
    bad = client.post("/move", json={"fen": chess.STARTING_FEN, "moves": ["e2e5"]})
    assert bad.status_code == 422
