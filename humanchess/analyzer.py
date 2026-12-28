"""Разбор партии: человеческие ходы (Maia) и, по желанию, сильнейшие (Stockfish)."""

import io
import math
import shutil

import chess
import chess.engine
import chess.pgn

from .model import HumanModel

DEFAULT_ELO = 1500
MATE_SCORE = 10_000
# Потеря шансов на выигрыш (в процентных пунктах) -> пометка, как на Lichess.
MARKS = [(30, "зевок"), (20, "ошибка"), (10, "неточность")]


def parse_pgn(text: str) -> chess.pgn.Game:
    try:
        game = chess.pgn.read_game(io.StringIO(text))
    except (IndexError, ValueError) as exc:  # python-chess падает на лишних скобках
        raise ValueError("Текст не похож на PGN") from exc
    if game is None or not game.variations:
        raise ValueError("В PGN не найдено ни одного хода")
    if game.errors:
        raise ValueError(f"Ошибка в PGN: {game.errors[0]}")
    if game.headers.get("Variant", "Standard").lower() not in ("standard", "from position"):
        raise ValueError("Поддерживаются только обычные шахматы")
    return game


def parse_fen(fen: str) -> chess.Board:
    try:
        board = chess.Board(fen)
    except ValueError as exc:
        raise ValueError(f"Некорректный FEN: {exc}") from exc
    if not board.is_valid():
        raise ValueError("Такая позиция невозможна")
    return board


def _header_elo(game: chess.pgn.Game, name: str) -> int:
    value = game.headers.get(name, "")
    return int(value) if value.isdecimal() and int(value) > 0 else DEFAULT_ELO


def _candidates(board: chess.Board, probs: dict[chess.Move, float], top: int) -> list[dict]:
    return [
        {"san": board.san(m), "uci": m.uci(), "probability": round(p, 4)}
        for m, p in list(probs.items())[:top]
    ]


def predict_position(
    model: HumanModel, board: chess.Board, elo: int, opponent_elo: int, top: int = 5
) -> list[dict]:
    return _candidates(board, model.predict([(board, elo, opponent_elo)])[0], top)


def win_percent(cp: int) -> float:
    """Шансы на победу по оценке движка (формула Lichess)."""
    return 100 / (1 + math.exp(-0.00368208 * cp))


def _stockfish(boards: list[chess.Board], seconds: float) -> list[tuple[int, chess.Move | None]]:
    """Оценка с точки зрения белых и лучший ход для каждой позиции."""
    path = shutil.which("stockfish")
    if path is None:
        raise RuntimeError("Stockfish не найден. Установите: brew install stockfish")
    result = []
    with chess.engine.SimpleEngine.popen_uci(path) as engine:
        for board in boards:
            outcome = board.outcome()
            if outcome is not None:
                sign = {True: 1, False: -1, None: 0}[outcome.winner]
                result.append((sign * MATE_SCORE, None))
                continue
            info = engine.analyse(board, chess.engine.Limit(time=seconds))
            result.append((info["score"].white().score(mate_score=MATE_SCORE), info["pv"][0]))
    return result


def analyze_game(
    model: HumanModel,
    game: chess.pgn.Game,
    white_elo: int | None = None,
    black_elo: int | None = None,
    top: int = 3,
    stockfish: bool = False,
    seconds: float = 0.1,
) -> dict:
    white_elo = white_elo or _header_elo(game, "WhiteElo")
    black_elo = black_elo or _header_elo(game, "BlackElo")

    board = game.board()
    boards = [board.copy()]
    for move in game.mainline_moves():
        board.push(move)
        boards.append(board.copy())
    played = board.move_stack

    predictions = model.predict([
        (b, white_elo, black_elo) if b.turn else (b, black_elo, white_elo)
        for b in boards[:-1]
    ])
    engine = _stockfish(boards, seconds) if stockfish else None

    moves = []
    for i, (before, move, probs) in enumerate(zip(boards, played, predictions)):
        item = {
            "number": before.fullmove_number,
            "color": "white" if before.turn else "black",
            "fen": before.fen(),
            "played": before.san(move),
            "played_uci": move.uci(),
            "played_probability": round(probs[move], 4),
            "human_moves": _candidates(before, probs, top),
        }
        if engine:
            (cp, best), (cp_after, _) = engine[i], engine[i + 1]
            sign = 1 if before.turn else -1
            loss = max(0.0, win_percent(sign * cp) - win_percent(sign * cp_after))
            if move == best:
                loss = 0.0
            item |= {
                "best_move": before.san(best) if best else None,
                "best_uci": best.uci() if best else None,
                "eval_cp": cp,
                "win_loss": round(loss, 1),
                "mark": next((name for limit, name in MARKS if loss >= limit), None),
            }
        moves.append(item)

    matches = sum(next(iter(p)) == m for p, m in zip(predictions, played))
    return {
        "white": game.headers.get("White", "?"),
        "black": game.headers.get("Black", "?"),
        "white_elo": white_elo,
        "black_elo": black_elo,
        "start_fen": boards[0].fen(),
        "match_rate": round(matches / len(played), 3),
        "moves": moves,
    }
