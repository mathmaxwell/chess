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
Для истории партий нужен вход через Google, Lichess или Chess.com. К одному профилю
можно подключить оба шахматных аккаунта.

Вход через **Lichess** работает сразу. На сервере укажите в `.env` адрес сайта: `BASE_URL`.

### Настройка входа через Google

1. В [Google Cloud Console](https://console.cloud.google.com/apis/credentials) создайте
   OAuth client ID типа **Web application**.
2. В **Authorized JavaScript origins** добавьте `http://localhost` и `http://localhost:8000`
   (позже и адрес своего сайта).
3. `cp .env.example .env`, впишите `GOOGLE_CLIENT_ID` и `SESSION_SECRET`, перезапустите сервер.

Открывайте сайт именно через `localhost`, а не `127.0.0.1`: Google сверяет адрес.

### Настройка входа через Chess.com

1. Отправьте [заявку](https://forms.gle/RwGLuZkwDysCj2GV7). Данные для неё: тип клиента
   **confidential**, scopes `openid profile`, redirect URI
   `http://localhost:8000/auth/chesscom/callback` (и такой же с адресом своего сайта).
2. После одобрения впишите в `.env` `CHESSCOM_CLIENT_ID` и `CHESSCOM_CLIENT_SECRET`.

Кнопка появится сама. Ник Chess.com приходит подтверждённым, вводить его не нужно.
Подробности: [документация Chess.com](https://chesscom.notion.site/Getting-started-with-Chess-com-OAuth-2-0-Server-5958e57c8c934a3aa7abda2d670969e8).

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
cburnett) под GPL-3.0, chess.js под BSD-2-Clause. Проект не связан с Chess.com.
