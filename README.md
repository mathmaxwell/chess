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

## Сайт

```bash
uvicorn humanchess.api:app
```

Откройте http://localhost:8000. Доска и разбор вставленного PGN работают без входа.
**Тренировка с Maia** идёт на самом сайте: модель играет как человек выбранного
рейтинга, подсказки включены.

**Lichess** подключается без регистрации приложения. После входа доступны история партий
и игра: случайный соперник, вызов по нику, компьютер. Ходы передаются через
[Board API](https://lichess.org/api#tag/Board). Правила Lichess запрещают любую помощь во
время партии, поэтому сервер отключает подсказки и разбор, пока партия не закончится.
Не убирайте эту проверку: аккаунты игроков могут заблокировать.

Для игры в `.env` нужен `SESSION_SECRET` (им шифруются ключи Lichess), а на сервере ещё
и `BASE_URL` с адресом сайта.

### Настройка входа через Google

1. В [Google Cloud Console](https://console.cloud.google.com/apis/credentials) создайте
   OAuth client ID типа **Web application**.
2. В **Authorized JavaScript origins** добавьте `http://localhost` и `http://localhost:8000`
   (позже и адрес своего сайта).
3. `cp .env.example .env`, впишите `GOOGLE_CLIENT_ID` и `SESSION_SECRET`, перезапустите сервер.

Открывайте сайт именно через `localhost`, а не `127.0.0.1`: Google сверяет адрес.

## API

- `POST /move`: `{"fen": "...", "elo": 1500}` → вероятные человеческие ходы
- `POST /analyze`: `{"pgn": "...", "stockfish": true}` → разбор партии

Документация: http://127.0.0.1:8000/docs. Модель сервера задаёт переменная `MAIA_MODEL`.

## Тесты

```bash
pytest
```

## Лицензии

Maia-3 распространяется под AGPL-3.0, Stockfish и доска chessground (вместе с фигурами
cburnett) под GPL-3.0, chess.js под BSD-2-Clause. Проект не связан с Lichess.
