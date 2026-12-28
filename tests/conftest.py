import sys
import threading
import time
from pathlib import Path

import pytest
import uvicorn
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).parent))
import fake_lichess

from humanchess import api, lichess, lichess_login, play, users


@pytest.fixture(scope="session")
def fake_host():
    server = uvicorn.Server(uvicorn.Config(fake_lichess.app, port=0, log_level="error"))
    threading.Thread(target=server.run, daemon=True).start()
    while not server.started:
        time.sleep(0.01)
    yield f"http://127.0.0.1:{server.servers[0].sockets[0].getsockname()[1]}"
    server.should_exit = True


@pytest.fixture
def client(monkeypatch, tmp_path, fake_host):
    """Сайт с пустой базой, подключённый к поддельному Lichess."""
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "test.db"))
    monkeypatch.setenv("GOOGLE_CLIENT_ID", "google-id")
    monkeypatch.setenv("SESSION_SECRET", "test-secret")
    monkeypatch.setenv("BASE_URL", "http://testserver")
    for module in (lichess, lichess_login, play):
        monkeypatch.setattr(module, "HOST", fake_host)
    for storage in (fake_lichess.games, fake_lichess.tokens, fake_lichess.cancelled, play._ongoing):
        storage.clear()
    users.init()
    return TestClient(api.app, follow_redirects=False)
