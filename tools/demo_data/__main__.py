"""Standalone development CLI; intentionally does not import app modules."""

import argparse
import json
import os
from pathlib import Path

from dotenv import dotenv_values
from pymongo import MongoClient
from pymongo.errors import PyMongoError

from .generator import DEMO_DATABASE, RULE_VERSION, DemoConfig, DemoDataError
from .storage import complement_database


def connection_uri(environment, env_file: Path) -> str:
    """Match the backend's environment/alias precedence without importing it."""
    sources = (environment, dotenv_values(env_file))
    for source in sources:
        for key in ("MONGO_URI", "MONGODB_URI"):
            if key in source and source[key] is not None:
                return source[key]
    return "mongodb://localhost:27017"


def run(config: DemoConfig, *, dry_run=False) -> dict:
    # The configured normal DB name is never used by this independent tool.
    env_file = Path(__file__).resolve().parents[2] / ".env"
    uri = connection_uri(os.environ, env_file)
    with MongoClient(uri, serverSelectionTimeoutMS=5000) as client:
        return complement_database(client[DEMO_DATABASE], config, dry_run=dry_run)


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Complementar dados ausentes somente no banco spacos_demo"
    )
    parser.add_argument("--seed", default="42")
    parser.add_argument("--fill-percent", type=int, default=60)
    parser.add_argument("--dry-run", action="store_true", help="Planejar sem gravar")
    args = parser.parse_args()
    try:
        config = DemoConfig(args.seed, args.fill_percent)
    except ValueError as error:
        parser.error(str(error))
    print(
        f"DEMONSTRACAO: {DEMO_DATABASE}; seed={config.seed!r}; "
        f"regras={RULE_VERSION}; preenchimento={config.fill_percent}%. "
        "Complementos sao ficticios, inclusive os selos de inclusao."
    )
    try:
        report = run(config, dry_run=args.dry_run)
    except DemoDataError as error:
        parser.exit(1, f"{error}\n")
    except ValueError:
        parser.exit(
            1, "Configuracao ou dados invalidos; confira a conexao e o snapshot.\n"
        )
    except PyMongoError as error:
        # Never print connection strings, server diagnostics or credentials.
        parser.exit(1, f"Complementacao interrompida ({type(error).__name__}).\n")
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
