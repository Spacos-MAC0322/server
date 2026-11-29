#!/usr/bin/env bash
# Local backend startup: MongoDB -> complete schema -> tests -> FastAPI.
set -Eeuo pipefail

SERVER_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
CHECK_ONLY=0
REFRESH_DATA=0
SYNC_LATEST=0
PUBLISH_IMPORTED=0
DEMO_DATA=0
DEMO_SEED=42
DEMO_FILL_PERCENT=60
DEMO_OPTIONS=0
COLLECT_ARGS=()
API_PID=""
MONGO_PID=""

die() { printf '\nErro: %s\n' "$*" >&2; exit 1; }
log() { printf '\n%s\n' "$*"; }

while [[ $# -gt 0 ]]; do
    case "$1" in
        --check) CHECK_ONLY=1; shift ;;
        --refresh-data) REFRESH_DATA=1; SYNC_LATEST=1; shift ;;
        --sync-latest) SYNC_LATEST=1; shift ;;
        --publish-imported) PUBLISH_IMPORTED=1; shift ;;
        --demo-data) DEMO_DATA=1; shift ;;
        --demo-seed|--demo-fill-percent)
            [[ $# -ge 2 && -n "$2" ]] || die "$1 exige um valor."
            if [[ "$1" == --demo-seed ]]; then
                DEMO_SEED="$2"
            else
                DEMO_FILL_PERCENT="$2"
            fi
            DEMO_OPTIONS=1
            shift 2
            ;;
        --output|--base-url|--page-size|--max-pages|--timeout)
            [[ $# -ge 2 && -n "$2" ]] || die "$1 exige um valor."
            COLLECT_ARGS+=("$1" "$2")
            shift 2
            ;;
        --help|-h)
            cat <<'HELP'
Uso: bash start.sh [opcoes]
MongoDB -> esquemas e indices -> testes -> importacao opcional -> API FastAPI.

  --check             Prepara e testa sem iniciar a API; importa se solicitado
  --refresh-data      Faz nova coleta completa e importa o snapshot no banco
  --sync-latest       Importa o ultimo snapshot completo, sem nova coleta
  --publish-imported  Publica para teste somente os locais importados em review
                      com localizacao valida; exige uma opcao de importacao
  --demo-data         Usa spacos_demo e complementa dados ausentes com ficcao
  --demo-seed VALOR   Seed estavel por local/campo (padrao: 42); exige --demo-data
  --demo-fill-percent N  Percentual de preenchimento de 0 a 100 (padrao: 60)
  --output DIR        Destino novo ou vazio para --refresh-data
  --base-url URL      Instancia usada na coleta
  --page-size N       Registros por pagina (padrao: 500)
  --max-pages N       Limite de paginas (padrao: 20)
  --timeout SEGUNDOS  Tempo por requisicao (padrao: 30)
HELP
            exit 0 ;;
        *) die "Opcao desconhecida: $1. Use --help." ;;
    esac
done
if [[ "$PUBLISH_IMPORTED" == 1 && "$SYNC_LATEST" == 0 ]]; then
    die '--publish-imported exige --refresh-data ou --sync-latest.'
fi
if [[ ${#COLLECT_ARGS[@]} -gt 0 && "$REFRESH_DATA" == 0 ]]; then
    die 'As opcoes de coleta exigem --refresh-data.'
fi
if [[ "$DEMO_OPTIONS" == 1 && "$DEMO_DATA" == 0 ]]; then
    die '--demo-seed e --demo-fill-percent exigem --demo-data.'
fi
[[ "$DEMO_FILL_PERCENT" =~ ^(100|[0-9]{1,2})$ ]] ||
    die '--demo-fill-percent exige um inteiro entre 0 e 100.'
[[ -n "${DEMO_SEED//[[:space:]]/}" ]] || die '--demo-seed nao pode ser vazia.'
if [[ "$DEMO_DATA" == 1 ]]; then
    # Select the isolated DB before any schema, import, test or API configuration.
    export MONGODB_DB_NAME=spacos_demo
    log 'MODO DEMONSTRACAO: banco spacos_demo; complementos ficticios habilitados.'
fi
TOTAL_STEPS=$((5 + SYNC_LATEST + DEMO_DATA))

cleanup() {
    local status=$?
    trap - EXIT INT TERM
    for pid in "$API_PID" "$MONGO_PID"; do
        if [[ -n "$pid" ]]; then
            kill "$pid" 2>/dev/null || true
        fi
    done
    for pid in "$API_PID" "$MONGO_PID"; do
        if [[ -n "$pid" ]]; then
            wait "$pid" 2>/dev/null || true
        fi
    done
    exit "$status"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

cd "$SERVER_DIR"

log "[1/$TOTAL_STEPS] Preparando o ambiente Python"
if [[ -n "${PYTHON:-}" ]]; then
    PYTHON_BIN="$PYTHON"
elif [[ -x .venv/Scripts/python.exe ]]; then
    PYTHON_BIN="$SERVER_DIR/.venv/Scripts/python.exe"
elif [[ -x .venv/bin/python ]]; then
    PYTHON_BIN="$SERVER_DIR/.venv/bin/python"
else
    PYTHON_BIN=""
    for candidate in python3 python; do
        if command -v "$candidate" >/dev/null 2>&1 &&
            "$candidate" -c 'import sys; sys.exit(sys.version_info < (3, 12))' 2>/dev/null; then
            PYTHON_BIN="$candidate"
            break
        fi
    done
    [[ -n "$PYTHON_BIN" ]] || die 'Instale Python 3.12 ou superior.'
    "$PYTHON_BIN" -m venv .venv
    if [[ -x .venv/Scripts/python.exe ]]; then
        PYTHON_BIN="$SERVER_DIR/.venv/Scripts/python.exe"
    else
        PYTHON_BIN="$SERVER_DIR/.venv/bin/python"
    fi
fi
"$PYTHON_BIN" -c 'import sys; sys.exit(sys.version_info < (3, 12))' ||
    die 'O ambiente selecionado precisa de Python 3.12 ou superior.'

if ! "$PYTHON_BIN" -c \
    'import fastapi, uvicorn, pytest, pytest_asyncio, pytest_cov, httpx, mongomock_motor, pydantic_settings, tenacity, cachetools, bcrypt, jwt, email_validator; from pymongo import AsyncMongoClient' \
    >/dev/null 2>&1; then
    "$PYTHON_BIN" -m pip install -e '.[test]'
fi

# Select the demo DB inside each interpreter, before application imports.
# An argv array keeps the API process under the existing cleanup lifecycle.
PYTHON_COMMAND=("$PYTHON_BIN")
if [[ "$DEMO_DATA" == 1 ]]; then
    PYTHON_COMMAND+=(-m tools.demo_data.launch)
fi

# Read only non-secret values. Never source .env as executable shell code.
STARTUP_CONFIG="$("${PYTHON_COMMAND[@]}" -m app.scripts.startup_config)" ||
    die 'Configuracao invalida. Verifique as variaveis de ambiente e o arquivo .env.'
STARTUP_CONFIG="${STARTUP_CONFIG//$'\r'/}"
read -r API_HOST API_PORT DEFAULT_LOCAL_MONGO <<< "$STARTUP_CONFIG"

if [[ "$CHECK_ONLY" == 0 ]]; then
    "${PYTHON_COMMAND[@]}" - "$API_HOST" "$API_PORT" <<'PY'
import socket
import sys

try:
    port = int(sys.argv[2])
    if not 1 <= port <= 65535:
        raise ValueError("porta fora do intervalo 1..65535")
    with socket.socket() as probe:
        probe.bind((sys.argv[1], port))
except (OSError, ValueError) as error:
    raise SystemExit(f"Nao foi possivel usar a porta da API: {error}. Configure API_PORT.")
PY
fi

mongo_ping() {
    "${PYTHON_COMMAND[@]}" - "$1" <<'PY'
import asyncio
import sys

from pymongo import AsyncMongoClient
from pymongo.errors import PyMongoError

from app.core.config import get_database_settings

async def main():
    attempts = int(sys.argv[1])
    settings = get_database_settings()
    async with AsyncMongoClient(
        settings.mongo_uri.get_secret_value(),
        serverSelectionTimeoutMS=1000, connectTimeoutMS=1000
    ) as client:
        for attempt in range(attempts):
            try:
                await client.admin.command("ping")
                return 0
            except PyMongoError as error:
                if attempt == attempts - 1:
                    print(f"MongoDB indisponivel ({type(error).__name__}).", file=sys.stderr)
                    return 1
                await asyncio.sleep(0.5)

raise SystemExit(asyncio.run(main()))
PY
}

log "[2/$TOTAL_STEPS] Verificando e iniciando o MongoDB"
if ! mongo_ping 1 >/dev/null 2>&1; then
    [[ "$DEFAULT_LOCAL_MONGO" == 1 ]] ||
        die 'A instancia configurada em MONGO_URI nao esta acessivel. Verifique a conexao.'

    case "$(uname -s)" in
        MINGW*|MSYS*|CYGWIN*)
            command -v powershell.exe >/dev/null 2>&1 ||
                die 'PowerShell nao encontrado para iniciar o servico MongoDB.'
            powershell.exe -NoProfile -NonInteractive -Command \
                '$ErrorActionPreference = "Stop"; $service = Get-Service -Name MongoDB -ErrorAction SilentlyContinue; if (-not $service) { throw "Instale MongoDB Community Server como servico do Windows." }; if ($service.Status -ne "Running") { Start-Service -Name MongoDB }' ||
                die 'Nao foi possivel iniciar MongoDB. Inicie o servico ou abra Git Bash como administrador.'
            ;;
        *)
            command -v mongod >/dev/null 2>&1 ||
                die 'Instale MongoDB Community Server e disponibilize mongod no PATH.'
            mkdir -p "$SERVER_DIR/.dev/mongodb"
            mongod --dbpath "$SERVER_DIR/.dev/mongodb" --bind_ip 127.0.0.1 \
                --port 27017 --logpath "$SERVER_DIR/.dev/mongodb.log" &
            MONGO_PID=$!
            ;;
    esac
    mongo_ping 30 || die 'O MongoDB nao ficou disponivel para inicializacao.'
fi

log "[3/$TOTAL_STEPS] Aplicando colecoes, validadores e indices"
"${PYTHON_COMMAND[@]}" -m app.scripts.init_db

log "[4/$TOTAL_STEPS] Executando testes unitarios e de integracao"
"${PYTHON_COMMAND[@]}" - <<'PY'
import os
import subprocess
import sys

from app.core.config import get_database_settings

settings = get_database_settings()
uri = settings.mongodb_test_uri or settings.mongo_uri
# A separate process measures coverage from the first application import.
# Pass credentials through its environment without printing them.
test_environment = os.environ.copy()
test_environment["MONGODB_TEST_URI"] = uri.get_secret_value()
raise SystemExit(subprocess.call([sys.executable, "-m", "pytest"], env=test_environment))
PY

if [[ "$DEMO_DATA" == 1 ]]; then
    "${PYTHON_COMMAND[@]}" -m pytest tools/demo_data/tests --no-cov -q
fi

if [[ "$SYNC_LATEST" == 1 ]]; then
    log "[5/$TOTAL_STEPS] Preparando os dados do Mapas Culturais"
    if [[ "$REFRESH_DATA" == 1 ]]; then
        # Share the prepared interpreter instead of creating a second environment.
        PYTHON="$PYTHON_BIN" bash "$SERVER_DIR/collect_mapas.sh" "${COLLECT_ARGS[@]}"
    fi
    IMPORT_ARGS=()
    if [[ "$PUBLISH_IMPORTED" == 1 ]]; then
        IMPORT_ARGS+=(--publish-imported)
    fi
    "${PYTHON_COMMAND[@]}" -m app.scripts.import_mapas_snapshot "${IMPORT_ARGS[@]}"
fi

if [[ "$DEMO_DATA" == 1 ]]; then
    log "[$((5 + SYNC_LATEST))/$TOTAL_STEPS] Complementando dados de demonstracao"
    "${PYTHON_COMMAND[@]}" -m tools.demo_data --seed "$DEMO_SEED" \
        --fill-percent "$DEMO_FILL_PERCENT"
fi

if [[ "$CHECK_ONLY" == 1 ]]; then
    log 'Preparacao concluida e testes aprovados. A API nao foi iniciada (--check).'
    exit 0
fi

log "[$TOTAL_STEPS/$TOTAL_STEPS] Iniciando a API em http://$API_HOST:$API_PORT"
printf 'Documentacao: http://%s:%s/docs\n' "$API_HOST" "$API_PORT"
printf 'Use Ctrl+C para encerrar a API.\n'
# Generate a missing local JWT secret inside the API's Python process.
"${PYTHON_COMMAND[@]}" -m app.scripts.serve --host "$API_HOST" --port "$API_PORT" &
API_PID=$!
wait "$API_PID"
