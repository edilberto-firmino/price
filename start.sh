#!/usr/bin/env bash
set -euo pipefail

# Simple bootstrapper to setup venv, install deps, run a quick test and start the Flask app
# Works on Linux/macOS and Git Bash on Windows

PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$PROJECT_DIR"

HOST="127.0.0.1"
PORT="5000"
RUN_TESTS=1

usage() {
  echo "Usage: $0 [--host HOST] [--port PORT] [--no-test]"
}

while [[ ${1:-} ]]; do
  case "$1" in
    --host) HOST="${2:-$HOST}"; shift 2 ;;
    --port) PORT="${2:-$PORT}"; shift 2 ;;
    --no-test) RUN_TESTS=0; shift ;;
    -h|--help) usage; exit 0 ;;
    *) echo "Unknown option: $1"; usage; exit 1 ;;
  esac
done

# 1) Create venv if missing
if [[ ! -d .venv ]]; then
  echo "[setup] Creating virtual environment .venv"
  if command -v python3 >/dev/null 2>&1; then
    python3 -m venv .venv || python -m venv .venv
  else
    python -m venv .venv
  fi
fi

# 2) Activate venv (supports Unix and Windows layout under Git Bash)
if [[ -f .venv/bin/activate ]]; then
  source .venv/bin/activate
elif [[ -f .venv/Scripts/activate ]]; then
  source .venv/Scripts/activate
else
  echo "[error] Could not find venv activation script" >&2
  exit 1
fi

# 3) Upgrade pip and install requirements
python -m pip install --upgrade pip
python -m pip install -r requirements.txt

# 4) Quick smoke test (optional)
if [[ "$RUN_TESTS" == "1" ]]; then
  echo "[test] Running quick population fetch test (Campinas,SP 2020-2021)"
  python ibge_population.py --cities "Campinas,SP" --years 2020-2021 --output _smoke_output.csv || true
  if [[ -f _smoke_output.csv ]]; then
    echo "[test] OK - sample CSV generated (_smoke_output.csv)"
  else
    echo "[test] WARNING - smoke test did not produce CSV (network or API issue)" >&2
  fi
fi

# 5) Start Flask app
export FLASK_ENV=development
# Ensure Flask binds to the requested host/port via app.py defaults or environment if needed
echo "[run] Starting Flask on http://${HOST}:${PORT}"
python app.py
