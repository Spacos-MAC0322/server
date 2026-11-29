import os
import subprocess
import sys
from pathlib import Path

import pytest


def launch(tmp_path, *arguments, stdin=None):
    environment = os.environ.copy()
    environment["MONGODB_DB_NAME"] = "spacos"
    root = Path(__file__).resolve().parents[3]
    environment["PYTHONPATH"] = os.pathsep.join((str(root), str(tmp_path)))
    return subprocess.run(
        [sys.executable, "-m", "tools.demo_data.launch", *arguments],
        cwd=tmp_path,
        env=environment,
        input=stdin,
        text=True,
        capture_output=True,
        timeout=15,
    )


@pytest.mark.parametrize("mode", ["-c", "-"])
def test_demo_overrides_normal_environment_and_dotenv_before_import(tmp_path, mode):
    (tmp_path / ".env").write_text("MONGODB_DB_NAME=spacos\n", encoding="utf-8")
    code = (
        "from app.core.config import DatabaseSettings; "
        "print(DatabaseSettings(_env_file='.env').mongodb_db_name)"
    )
    result = (
        launch(tmp_path, mode, code)
        if mode == "-c"
        else launch(tmp_path, mode, stdin=code)
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "spacos_demo"


def test_module_receives_demo_database_and_original_arguments(tmp_path):
    (tmp_path / "startup_probe.py").write_text(
        "import os, sys\n"
        "print(os.environ['MONGODB_DB_NAME'])\n"
        "print(sys.argv[1:])\n",
        encoding="utf-8",
    )
    result = launch(tmp_path, "-m", "startup_probe", "argument with spaces")
    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines() == [
        "spacos_demo",
        "['argument with spaces']",
    ]


def test_stdin_keeps_arguments_and_exit_code(tmp_path):
    result = launch(
        tmp_path, "-", "3", stdin="import sys; print(sys.argv); raise SystemExit(7)"
    )
    assert result.returncode == 7
    assert result.stdout.strip() == "['-', '3']"


@pytest.mark.parametrize("arguments", [[], ["-m"], ["-c"], ["script.py"]])
def test_invalid_invocation_is_rejected(tmp_path, arguments):
    result = launch(tmp_path, *arguments)
    assert result.returncode != 0
