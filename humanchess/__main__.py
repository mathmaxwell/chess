"""Запуск: python -m humanchess game.pgn [--elo 1500] [--stockfish]"""

import argparse
from pathlib import Path

from .analyzer import analyze_game, parse_pgn
from .model import HumanModel


def main():
    parser = argparse.ArgumentParser(prog="python -m humanchess")
    parser.add_argument("pgn", type=Path, help="файл с партией")
    parser.add_argument("--elo", type=int, help="рейтинг обоих игроков (иначе берётся из PGN)")
    parser.add_argument("--model", default="maia3-5m",
                        choices=["maia3-5m", "maia3-23m", "maia3-79m"])
    parser.add_argument("--stockfish", action="store_true", help="добавить лучший ход и ошибки")
    args = parser.parse_args()

    try:
        game = parse_pgn(args.pgn.read_text(encoding="utf-8-sig"))
        report = analyze_game(HumanModel(args.model), game, args.elo, args.elo,
                              stockfish=args.stockfish)
    except (OSError, ValueError, RuntimeError) as exc:
        parser.error(str(exc))

    print(f"{report['white']} ({report['white_elo']}) — {report['black']} ({report['black_elo']})")
    for m in report["moves"]:
        dots = "." if m["color"] == "white" else "..."
        human = ", ".join(f"{c['san']} {c['probability']:.0%}" for c in m["human_moves"])
        line = f"{str(m['number']) + dots:<6}{m['played']:<8} люди: {human:<36}"
        if args.stockfish:
            line += f" лучший: {m['best_move']}"
            if m["mark"]:
                line += f"  [{m['mark']}]"
        print(line.rstrip())
    print(f"Угадано ходов: {report['match_rate']:.0%}")


if __name__ == "__main__":
    main()
