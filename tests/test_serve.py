import os
from unittest.mock import Mock

import jwt
import pytest

from app.core import security
from app.core.config import Settings
from app.scripts import serve


def test_generated_secret_can_sign_tokens_and_is_not_printed(monkeypatch, capsys):
    monkeypatch.delenv("JWT_SECRET", raising=False)
    monkeypatch.setattr(serve, "get_settings", lambda: Settings(_env_file=None))
    serve.prepare_security()
    secret = os.environ["JWT_SECRET"]
    assert len(secret) >= 32
    security.configure_security(Settings(_env_file=None))
    token, _ = security.create_access_token("test-user")
    assert jwt.decode(token, secret, algorithms=["HS256"])["sub"] == "test-user"
    assert secret not in capsys.readouterr().out
    serve.prepare_security()
    assert os.environ["JWT_SECRET"] == secret


@pytest.mark.parametrize("source", ["environment", "dotenv"])
def test_existing_secret_is_preserved(monkeypatch, tmp_path, capsys, source):
    secret = "configured-test-secret-with-at-least-32-chars"
    env_file = tmp_path / ".env"
    if source == "environment":
        monkeypatch.setenv("JWT_SECRET", secret)
    else:
        monkeypatch.delenv("JWT_SECRET", raising=False)
        env_file.write_text(f"JWT_SECRET={secret}\n", encoding="utf-8")
    monkeypatch.setattr(serve, "get_settings", lambda: Settings(_env_file=env_file))
    generator = Mock(side_effect=AssertionError("Must keep the configured secret"))
    monkeypatch.setattr(serve.secrets, "token_urlsafe", generator)
    serve.prepare_security()
    generator.assert_not_called()
    assert Settings(_env_file=env_file).jwt_secret.get_secret_value() == secret
    assert capsys.readouterr().out == ""


def test_server_sees_secret_before_loading_the_application(monkeypatch):
    monkeypatch.delenv("JWT_SECRET", raising=False)
    monkeypatch.setattr(serve, "get_settings", lambda: Settings(_env_file=None))
    monkeypatch.setattr("sys.argv", ["serve", "--host", "127.0.0.1", "--port", "8123"])

    def run(application, *, host, port):
        assert application == "app.main:app"
        assert (host, port) == ("127.0.0.1", 8123)
        security.configure_security(Settings(_env_file=None))

    runner = Mock(side_effect=run)
    monkeypatch.setattr(serve.uvicorn, "run", runner)
    serve.main()
    runner.assert_called_once()
