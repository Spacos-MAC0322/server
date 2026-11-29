"""Start the local API with authentication configured in the same process."""

import argparse
import os
import secrets

import uvicorn

from app.core.config import get_settings


def prepare_security() -> None:
    """Keep configured secrets; generate a local fallback before API imports."""
    if get_settings().jwt_secret is not None:
        return
    os.environ["JWT_SECRET"] = secrets.token_urlsafe(32)
    print(
        "Aviso: JWT_SECRET nao definido no terminal nem no .env; "
        "usando um segredo temporario.",
        flush=True,
    )
    print(
        "Os logins expiram quando a API reiniciar. "
        "Defina JWT_SECRET no .env para manter as sessoes.",
        flush=True,
    )


def main() -> None:
    parser = argparse.ArgumentParser(description="Iniciar a API local")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8000)
    args = parser.parse_args()
    prepare_security()
    uvicorn.run("app.main:app", host=args.host, port=args.port)


if __name__ == "__main__":
    main()
