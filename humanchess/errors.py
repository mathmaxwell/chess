class LichessError(Exception):
    """Ошибка Lichess с текстом для пользователя."""

    def __init__(self, message: str, status: int = 502):
        super().__init__(message)
        self.status = status


class LoginError(Exception):
    pass
