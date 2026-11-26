#!/usr/bin/env bash
# Run the API and the web server until either one exits, then stop both.
# `just serve` runs this in the foreground and `just up` in the background;
# both export VIEWER_PORT, VIEWER_API_PORT and the VIEWER_* paths and build
# the frontend first.
set -eu
api=
web=
phone=
trap 'kill $api $web $phone 2>/dev/null; wait' EXIT
trap 'exit' INT TERM HUP
# The run folder holds the phone listener's state, trusted only because no one else can write it
# (F2413). stat -f is macOS's.
(umask 077 && mkdir -p "$VIEWER_RUN_DIR")
if [[ $(stat -f '%u %Lp' "$VIEWER_RUN_DIR") != "$(id -u) 700" ]]; then
    echo "The run folder $VIEWER_RUN_DIR must be yours with mode 0700: keep VIEWER_RUN_DIR in a private folder such as ~/.hive/viewer." >&2
    exit 1
fi
uv run --project backend --frozen uvicorn session_viewer_backend.api:app \
    --host 127.0.0.1 --port "$VIEWER_API_PORT" &
api=$!
(cd frontend && exec node_modules/.bin/vite preview \
    --host 127.0.0.1 --port "$VIEWER_PORT" --strictPort) &
web=$!
# The iPhone app's listener (docs/phone-api.md), only once its addresses are in .env. Its exit never
# stops the viewer: the loop below does not watch it. The viewer's exit stops it, through the trap.
if [[ -n ${VIEWER_PHONE_BIND:-} && -n ${VIEWER_PHONE_BIND6:-} && -n ${VIEWER_PHONE_PEER:-} && -n ${VIEWER_PHONE_PEER6:-} ]]; then
    scripts/run_phone.sh &
    phone=$!
fi
# macOS bash 3.2 has no `wait -n`.
while kill -0 "$api" 2>/dev/null && kill -0 "$web" 2>/dev/null; do sleep 1; done
