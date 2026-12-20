#!/bin/bash
# Share N1 Hotspot Lab through ngrok so other people can open it.
#
#   ./run_public.sh
#   PORT=5005 NGROK_BASIC_AUTH='demo:secret' ./run_public.sh
#
# The app itself stays bound to 127.0.0.1; ngrok creates the public HTTPS URL.
# If the app is already running on PORT, this script reuses it and leaves it
# running when you press Ctrl-C.  If the script started the app, it stops the
# app and the tunnel together on exit.
set -u

cd "$(dirname "$0")" || exit 1

PORT="${PORT:-5005}"
HOST="${HOST:-127.0.0.1}"
PY="${PYTHON:-}"
if [ -z "$PY" ]; then
  if [ -x "./.venv/bin/python3" ]; then
    PY="./.venv/bin/python3"
  elif [ -x "../n1env/bin/python3" ]; then
    PY="../n1env/bin/python3"
  else
    PY="python3"
  fi
fi

if ! command -v ngrok >/dev/null 2>&1; then
  cat <<'EOF'
ngrok is not installed.

Install it with Homebrew:
  brew install ngrok/ngrok/ngrok

or download it from https://ngrok.com/download and put `ngrok` on PATH.
Then add your free authtoken once:
  ngrok config add-authtoken <YOUR_TOKEN>
EOF
  exit 1
fi

APP_LOG="$(mktemp -t n1-app.XXXXXX.log)"
NGROK_LOG="$(mktemp -t n1-ngrok.XXXXXX.log)"
APP_PID=""
NGROK_PID=""
STARTED_APP=0

cleanup() {
  if [ -n "$NGROK_PID" ]; then
    kill "$NGROK_PID" 2>/dev/null || true
    wait "$NGROK_PID" 2>/dev/null || true
  fi
  if [ "$STARTED_APP" -eq 1 ] && [ -n "$APP_PID" ]; then
    kill "$APP_PID" 2>/dev/null || true
    wait "$APP_PID" 2>/dev/null || true
  fi
  rm -f "$APP_LOG" "$NGROK_LOG"
}
trap cleanup EXIT INT TERM

if ! curl -fsS "http://$HOST:$PORT/health" >/dev/null 2>&1; then
  echo "Starting N1 Hotspot Lab on http://$HOST:$PORT ..."
  "$PY" app.py --host "$HOST" --port "$PORT" --no-browser >"$APP_LOG" 2>&1 &
  APP_PID=$!
  STARTED_APP=1
  ready=0
  for _ in $(seq 1 80); do
    if curl -fsS "http://$HOST:$PORT/health" >/dev/null 2>&1; then
      ready=1
      break
    fi
    if ! kill -0 "$APP_PID" 2>/dev/null; then
      echo "The app failed to start. Last log lines:"
      tail -30 "$APP_LOG"
      exit 1
    fi
    sleep 0.5
  done
  if [ "$ready" -ne 1 ]; then
    echo "Timed out waiting for http://$HOST:$PORT/health. Last log lines:"
    tail -30 "$APP_LOG"
    exit 1
  fi
else
  echo "Using the N1 Hotspot Lab already running on http://$HOST:$PORT"
fi

NGROK_ARGS=(http "$PORT" --log=stdout --log-format=logfmt)
if [ -n "${NGROK_DOMAIN:-}" ]; then
  NGROK_ARGS+=(--url "$NGROK_DOMAIN")
fi
if [ -n "${NGROK_BASIC_AUTH:-}" ]; then
  NGROK_ARGS+=(--basic-auth "$NGROK_BASIC_AUTH")
  echo "HTTP basic authentication is enabled (NGROK_BASIC_AUTH)."
else
  echo "No ngrok basic authentication set: anyone with the URL can use the app."
  echo "Set NGROK_BASIC_AUTH='user:password' to require a login."
fi

echo "Opening ngrok tunnel to port $PORT ..."
ngrok "${NGROK_ARGS[@]}" >"$NGROK_LOG" 2>&1 &
NGROK_PID=$!

URL=""
for _ in $(seq 1 80); do
  URL="$(curl -fsS http://127.0.0.1:4040/api/tunnels 2>/dev/null | "$PY" -c '
import json, sys
try:
    data = json.load(sys.stdin)
except Exception:
    raise SystemExit(0)
for tunnel in data.get("tunnels") or []:
    public = tunnel.get("public_url") or ""
    if public.startswith("https://"):
        print(public)
        break
' 2>/dev/null || true)"
  if [ -n "$URL" ]; then
    break
  fi
  if ! kill -0 "$NGROK_PID" 2>/dev/null; then
    echo "ngrok failed to start. Last log lines:"
    tail -40 "$NGROK_LOG"
    echo
    echo "If this is an authtoken error, run: ngrok config add-authtoken <YOUR_TOKEN>"
    exit 1
  fi
  sleep 0.5
done

if [ -z "$URL" ]; then
  echo "ngrok did not report a public URL. Last log lines:"
  tail -40 "$NGROK_LOG"
  exit 1
fi

echo
echo "  N1 Hotspot Lab is public at:  $URL"
echo "  Local site:                   http://$HOST:$PORT"
echo
echo "Press Ctrl-C to close the tunnel."
if [ "$STARTED_APP" -eq 1 ]; then
  echo "(The app process started by this script will also stop.)"
else
  echo "(The already-running app will stay up.)"
fi

wait "$NGROK_PID"
