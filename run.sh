#!/bin/bash
cd "$(dirname "$0")" || exit 1

PY="python3"
if [ -x "./.venv/bin/python3" ]; then
  PY="./.venv/bin/python3"
elif [ -x "../n1env/bin/python3" ]; then
  PY="../n1env/bin/python3"
fi

"$PY" -c "import flask, pandas, sklearn, matplotlib, PIL" 2>/dev/null || {
  echo "Missing Python libraries. Run:  $PY -m pip install -r requirements.txt"
  exit 1
}

exec "$PY" app.py "$@"
