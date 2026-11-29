import ast
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from tools.demo_data import __main__ as cli
from tools.demo_data.__main__ import connection_uri
from tools.demo_data.generator import DemoConfig, DemoDataError


def test_connection_precedence_matches_environment_and_legacy_alias(tmp_path):
    env_file = tmp_path / ".env"
    env_file.write_text(
        "MONGO_URI=mongodb://file-primary:27017\n"
        "MONGODB_URI=mongodb://file-alias:27017\n",
        encoding="utf-8",
    )
    assert connection_uri({}, env_file) == "mongodb://file-primary:27017"
    assert connection_uri({"MONGODB_URI": "mongodb://env-alias:27017"}, env_file) == (
        "mongodb://env-alias:27017"
    )
    assert connection_uri(
        {
            "MONGO_URI": "mongodb://env-primary:27017",
            "MONGODB_URI": "mongodb://env-alias:27017",
        },
        env_file,
    ) == ("mongodb://env-primary:27017")
    assert connection_uri({}, tmp_path / "absent.env") == "mongodb://localhost:27017"


def test_development_tool_does_not_import_application_modules():
    root = Path(__file__).parents[1]
    for source in root.glob("*.py"):
        for node in ast.walk(ast.parse(source.read_text(encoding="utf-8"))):
            if isinstance(node, ast.ImportFrom):
                assert not (node.module or "").startswith("app")
            elif isinstance(node, ast.Import):
                assert all(not name.name.startswith("app") for name in node.names)


def test_standalone_cli_ignores_normal_database_name(monkeypatch):
    monkeypatch.setenv("MONGODB_DB_NAME", "spacos")
    client = MagicMock()
    constructor = MagicMock(return_value=client)
    complement = MagicMock(return_value={"dry_run": True})
    monkeypatch.setattr(cli, "MongoClient", constructor)
    monkeypatch.setattr(cli, "complement_database", complement)
    assert cli.run(DemoConfig(), dry_run=True) == {"dry_run": True}
    client.__enter__.return_value.__getitem__.assert_called_once_with("spacos_demo")
    assert complement.call_args.kwargs == {"dry_run": True}


@pytest.mark.parametrize(
    "arguments",
    [
        ["--fill-percent", "101"],
        ["--fill-percent", "-1"],
        ["--seed", " "],
    ],
)
def test_cli_rejects_invalid_arguments_before_connecting(monkeypatch, arguments):
    constructor = MagicMock()
    monkeypatch.setattr(cli, "MongoClient", constructor)
    monkeypatch.setattr("sys.argv", ["demo_data", *arguments])
    with pytest.raises(SystemExit) as error:
        cli.main()
    assert error.value.code == 2
    constructor.assert_not_called()


def test_empty_database_error_explains_how_to_proceed(monkeypatch, capsys):
    monkeypatch.setattr("sys.argv", ["demo_data"])
    monkeypatch.setattr(
        cli,
        "run",
        MagicMock(
            side_effect=DemoDataError(
                "Banco demo vazio; importe um snapshot antes de complementar"
            )
        ),
    )
    with pytest.raises(SystemExit) as error:
        cli.main()
    assert error.value.code == 1
    assert "Banco demo vazio; importe um snapshot" in capsys.readouterr().err
