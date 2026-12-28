# Human Chess

Показывает, какой ход вероятнее всего сделал бы человек заданного рейтинга.
Ходы предсказывает [Maia-3](https://github.com/CSSLab/maia3), сильнейший ход
(по желанию) считает Stockfish.

## Установка

```bash
brew install stockfish
uv venv --python 3.12 .venv
uv pip install --python .venv/bin/python -r requirements.txt
source .venv/bin/activate
```

При первом запуске скачиваются веса модели.

## Партия из файла

```bash
python -m humanchess examples/game.pgn --stockfish
```

Рейтинги берутся из PGN, `--elo 1200` задаёт свой, `--model maia3-79m` включает
более точную, но медленную модель.

## API

```bash
uvicorn humanchess.api:app
```

- `POST /move`: `{"fen": "...", "elo": 1500}` → вероятные человеческие ходы
- `POST /analyze`: `{"pgn": "...", "stockfish": true}` → разбор партии

Документация: http://127.0.0.1:8000/docs. Модель сервера задаёт переменная `MAIA_MODEL`.

## Тесты

```bash
pytest
```

## Лицензии

Maia-3 распространяется под AGPL-3.0, Stockfish под GPL-3.0.
