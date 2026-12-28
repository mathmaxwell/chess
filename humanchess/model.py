"""Предсказание человеческих ходов с помощью Maia-3."""

from collections import deque
from threading import Lock

import chess
import torch
from maia3.dataset import get_legal_moves_mask, tokenize_board
from maia3.uci import Maia3UCIEngine, parse_args
from maia3.utils import mirror_move

BATCH_SIZE = 64


class HumanModel:
    def __init__(self, name: str = "maia3-5m"):
        self.name = name
        self._engine = Maia3UCIEngine(parse_args(["--model", name]))
        self._engine.ensure_model_loaded()
        self._lock = Lock()

    def _tokens(self, board: chess.Board) -> torch.Tensor:
        """Модель видит текущую позицию и несколько предыдущих."""
        size = self._engine.cfg.history
        replay = board.copy(stack=size - 1)
        positions = deque([tokenize_board(replay)])
        while replay.move_stack:
            replay.pop()
            positions.appendleft(tokenize_board(replay))
        return self._engine._tokens_from_history(deque(positions, maxlen=size))

    def predict(
        self, positions: list[tuple[chess.Board, int, int]]
    ) -> list[dict[chess.Move, float]]:
        """Для каждой тройки (позиция, рейтинг ходящего, рейтинг соперника)
        возвращает вероятности всех легальных ходов, от частых к редким."""
        result = []
        for start in range(0, len(positions), BATCH_SIZE):
            result += self._predict_batch(positions[start:start + BATCH_SIZE])
        return result

    @torch.no_grad()
    def _predict_batch(self, positions):
        device = self._engine.cfg.device
        vocab = self._engine.all_moves_dict
        tokens = torch.stack([self._tokens(b) for b, _, _ in positions]).to(device)
        own = torch.tensor([e for _, e, _ in positions], device=device)
        opponent = torch.tensor([e for _, _, e in positions], device=device)
        with self._lock:
            logits = self._engine.model(tokens, own, opponent)[0].float().cpu()

        result = []
        for (board, _, _), row in zip(positions, logits):
            legal = list(board.legal_moves)
            if not legal:
                result.append({})
                continue
            mask = get_legal_moves_mask(board, vocab).bool()
            probs = torch.softmax(row.masked_fill(~mask, float("-inf")), dim=-1)
            # Ходы чёрных модель видит зеркально, как будто ходят белые.
            black = board.turn == chess.BLACK
            moves = {
                m: probs[vocab[mirror_move(m.uci()) if black else m.uci()]].item()
                for m in legal
            }
            result.append(dict(sorted(moves.items(), key=lambda x: -x[1])))
        return result
