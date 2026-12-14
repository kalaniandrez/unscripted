#!/bin/bash
# Start the listener (if it isn't running) and open a talk in your browser.
#   ./start.sh                 # talks/example.js
#   ./start.sh my-video        # talks/my-video.js
#   ./start.sh my-video es     # and transcribe in Spanish (any Whisper language code)
# Local only: the listener serves on 127.0.0.1:4492, calls no cloud service, and turns off after 20 idle minutes.
# The first time you press Listen, macOS asks whether Terminal may use the microphone: allow it.
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
TALK="${1:-example}"
LANGUAGE="${2:-en}"
PORT=4492
URL="http://127.0.0.1:$PORT/?talk=$TALK"
PY="$HERE/.venv/bin/python3"; [ -x "$PY" ] || PY=python3
if ! curl -s -m 1 "http://127.0.0.1:$PORT/api/ping" >/dev/null 2>&1; then
  mkdir -p "$HOME/Library/Logs"
  echo "Starting the listener (the first run downloads the model, about 1.6 GB; after that it loads in ~10 s)…"
  nohup "$PY" "$HERE/listener.py" --port "$PORT" --language "$LANGUAGE" >> "$HOME/Library/Logs/unscripted-listener.log" 2>&1 &
  for _ in $(seq 1 100); do curl -s -m 1 "http://127.0.0.1:$PORT/api/ping" >/dev/null 2>&1 && break; sleep 0.2; done
fi
open "$URL"
echo "Unscripted: $URL"
echo "Listener log: ~/Library/Logs/unscripted-listener.log"
