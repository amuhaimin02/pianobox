#!/usr/bin/env bash
# Launch the PianoBox Hub UI against simulated data.
#
# Serves the Hub SPA at / through Vite with the demo API in
# hub/client/preview/demo-api.mjs, so
# no PianoBox install is needed. Edits under hub/client hot-reload in the browser.
#
# Usage: ./simulate.sh [--port 8767] [--host 127.0.0.1] [--no-open]

set -eu

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
CLIENT_DIR="$ROOT/hub/client"
VITE_BIN="$CLIENT_DIR/node_modules/.bin/vite"

PORT=8767
HOST=127.0.0.1
OPEN=1

die() {
  echo "simulate: $*" >&2
  exit 1
}

usage() {
  cat <<'EOF'
Usage: ./simulate.sh [options]

Launch the PianoBox Hub UI with simulated data (no PianoBox install needed).
Vite serves the real Svelte app and hot-reloads edits under hub/client.

Options:
  --port <number>   Port to listen on (default: 8767)
  --host <address>  Address to bind (default: 127.0.0.1)
  --no-open         Do not open the browser
  --open            Open the browser (default)
  -h, --help        Show this help

Set PIANOBOX_PIN to preview the Hub PIN sign-in screen, for example:
  PIANOBOX_PIN=1234 ./simulate.sh
EOF
}

while [ $# -gt 0 ]; do
  case "$1" in
    --port)
      [ $# -ge 2 ] || die "--port needs a value."
      PORT="$2"
      shift 2
      ;;
    --port=*)
      PORT="${1#*=}"
      shift
      ;;
    --host)
      [ $# -ge 2 ] || die "--host needs a value."
      HOST="$2"
      shift 2
      ;;
    --host=*)
      HOST="${1#*=}"
      shift
      ;;
    --no-open)
      OPEN=0
      shift
      ;;
    --open)
      OPEN=1
      shift
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    *)
      die "unknown option: $1. Use --help for usage."
      ;;
  esac
done

case "$PORT" in
  ''|*[!0-9]*) die "--port must be an integer from 1 to 65535." ;;
esac
[ "$PORT" -ge 1 ] && [ "$PORT" -le 65535 ] || die "--port must be an integer from 1 to 65535."

command -v node >/dev/null 2>&1 || die "Node.js is required but was not found."
NODE_MAJOR="$(node -p 'process.versions.node.split(".")[0]')"
[ "$NODE_MAJOR" -ge 24 ] || die "Node 24 or newer is required (found $(node -v))."

[ -d "$CLIENT_DIR" ] || die "missing client directory: $CLIENT_DIR"

if [ ! -x "$VITE_BIN" ]; then
  command -v npm >/dev/null 2>&1 || die "npm is required to install Hub client dependencies."
  echo "simulate: installing Hub client dependencies..."
  if [ -f "$CLIENT_DIR/package-lock.json" ]; then
    (cd "$CLIENT_DIR" && npm ci) || die "dependency install failed."
  else
    (cd "$CLIENT_DIR" && npm install) || die "dependency install failed."
  fi
fi

case "$HOST" in
  0.0.0.0|::) DISPLAY_HOST="127.0.0.1" ;;
  *) DISPLAY_HOST="$HOST" ;;
esac

echo
echo "PianoBox Hub simulation"
echo "  URL:  http://$DISPLAY_HOST:$PORT"
echo "  Data: hub/client/preview/demo-api.mjs"
if [ -n "${PIANOBOX_PIN:-}" ]; then
  echo "  PIN:  enabled (demo)"
fi
echo "  Svelte edits under hub/client hot-reload automatically. Press Ctrl+C to stop."
echo

cd "$CLIENT_DIR"
if [ "$OPEN" -eq 1 ]; then
  exec "$VITE_BIN" --config preview/vite.config.mjs --host "$HOST" --port "$PORT" --open
else
  exec "$VITE_BIN" --config preview/vite.config.mjs --host "$HOST" --port "$PORT"
fi
