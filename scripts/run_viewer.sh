#!/usr/bin/env bash
# Run the API and the web server until either one exits, then stop both.
# `just serve` runs this in the foreground and `just up` in the background;
# both export VIEWER_PORT, VIEWER_API_SOCKET and the VIEWER_* paths and build
# the frontend first.
set -eu
api=
web=
pid_file=
# || true: kill with no PID (nothing started yet) or a PID already gone must not replace the exit status.
trap 'kill $api $web 2>/dev/null || true; wait; [[ -z $pid_file ]] || rm -f "$pid_file"' EXIT
trap 'exit' INT TERM HUP
# The backend listens only on a Unix socket, in a folder only the owner can open (SHE-1100, F2382).
folder=$(dirname "$VIEWER_API_SOCKET")
(umask 077 && mkdir -p "$folder")
# The socket and vite.pid are trusted because no one else can write this folder (stat -f is macOS's).
if [[ $(stat -f '%u %Lp' "$folder") != "$(id -u) 700" ]]; then
    echo "The socket's folder $folder must be yours with mode 0700: keep VIEWER_API_SOCKET in a private folder such as ~/.hive/viewer." >&2
    exit 1
fi
# uvicorn cannot bind over a socket file a crash or reboot left behind; one that answers is still running.
if [[ -S $VIEWER_API_SOCKET ]]; then
    if curl --silent --output /dev/null --unix-socket "$VIEWER_API_SOCKET" http://127.0.0.1/api/health; then
        echo "A viewer backend already listens on $VIEWER_API_SOCKET." >&2
        exit 1
    fi
    rm -f "$VIEWER_API_SOCKET"
fi
uv run --project backend --frozen uvicorn session_viewer_backend.api:app \
    --uds "$VIEWER_API_SOCKET" &
api=$!
(cd frontend && exec node_modules/.bin/vite preview \
    --host 127.0.0.1 --port "$VIEWER_PORT" --strictPort) &
web=$!
# check_viewer.sh sends nothing to the port unless this PID holds it (SHE-1100 D2). The folder is
# private (checked above), so no worker can write the file.
pid_file="$folder/vite.pid"
echo "$web" > "$pid_file"
# macOS bash 3.2 has no `wait -n`.
while kill -0 "$api" 2>/dev/null && kill -0 "$web" 2>/dev/null; do sleep 1; done
