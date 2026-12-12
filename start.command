#!/bin/bash
# Double-click this file to start N1 Hotspot Lab.
cd "$(dirname "$0")" || exit 1

PY=""
ROOT="$(pwd)"

# 1. A venv inside this project
if [ -x "$ROOT/.venv/bin/python3" ]; then
  PY="$ROOT/.venv/bin/python3"
# 2. The existing accident-agent environment next door
elif [ -x "$ROOT/../n1env/bin/python3" ]; then
  PY="$ROOT/../n1env/bin/python3"
# 3. The terminal's python3, if it already has the libraries
elif command -v python3 >/dev/null 2>&1 && python3 -c "import flask, pandas, sklearn, matplotlib, PIL" >/dev/null 2>&1; then
  PY="python3"
fi

if [ -z "$PY" ]; then
  echo "Creating a local Python environment…"
  python3 -m venv .venv || { echo "Could not create .venv"; read -r -p "Press Enter to close…"; exit 1; }
  PY="$ROOT/.venv/bin/python3"
  "$PY" -m pip install --quiet --upgrade pip
  "$PY" -m pip install --quiet -r requirements.txt || { echo "Could not install requirements."; read -r -p "Press Enter to close…"; exit 1; }
fi

echo "Starting N1 Hotspot Lab with $PY"
"$PY" app.py
read -r -p "Server stopped. Press Enter to close…"
