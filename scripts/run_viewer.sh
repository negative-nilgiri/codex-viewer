#!/usr/bin/env bash
# Run the API and the web server until either one exits, then stop both.
# `just serve` runs this in the foreground and `just up` in the background;
# both export VIEWER_PORT, VIEWER_API_PORT and the VIEWER_* paths and build
# the frontend first.
set -eu
api=
web=
phone=
viewer_pid_file=
locked=
# || true: kill with no PID (nothing started yet) or a PID already gone must not stop the trap.
# Only a run that wrote the PID file removes it, and only while it still holds this run's PID: a
# refused start, or a run that lost a race for the file, leaves a live viewer's alone.
trap 'kill $api $web $phone 2>/dev/null || true; wait
    [[ -z $locked ]] || rmdir "$VIEWER_RUN_DIR/start.lock" 2>/dev/null || true
    if [[ -n $viewer_pid_file && $(cat "$viewer_pid_file" 2>/dev/null) == "$$" ]]; then
        rm -f "$viewer_pid_file"
    fi' EXIT
trap 'exit' INT TERM HUP
# The run folder holds this instance's PID file and the phone listener's state (F2413). The mode keeps
# out other users; workers run as the owner, and hive's sandbox denying writes under ~/.hive, the
# default folder, keeps them out (F2524). stat -f is macOS's.
(umask 077 && mkdir -p "$VIEWER_RUN_DIR")
if [[ $(stat -f '%u %Lp' "$VIEWER_RUN_DIR") != "$(id -u) 700" ]]; then
    echo "The run folder $VIEWER_RUN_DIR must be yours with mode 0700: keep VIEWER_RUN_DIR in a private folder such as ~/.hive/viewer." >&2
    exit 1
fi
# Of two runs started at once, only one checks and writes the PID file (F2521): mkdir is atomic.
if ! mkdir "$VIEWER_RUN_DIR/start.lock" 2>/dev/null; then
    echo "Another viewer is starting from $VIEWER_RUN_DIR. If none is, remove $VIEWER_RUN_DIR/start.lock." >&2
    exit 1
fi
locked=yes
# One viewer per run folder: a second would overwrite the first's PID file, then remove it on exit.
if pid=$(scripts/viewer_pid.sh); then
    echo "A viewer (run_viewer.sh, PID $pid) already runs from $VIEWER_RUN_DIR." >&2
    exit 1
fi
# just up, just down and just health find this instance by it (scripts/viewer_pid.sh), never by a
# process pattern. viewer_pid.sh found no live viewer, so a file left there is stale.
viewer_pid_file="$VIEWER_RUN_DIR/viewer.pid"
echo $$ > "$viewer_pid_file"
rmdir "$VIEWER_RUN_DIR/start.lock"
locked=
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
# A server exited on its own (a stop asked with TERM or INT never gets here): the listener goes
# with it, so tell the owner as run_phone.sh does for the listener's own exit (F2522).
if [[ -n $phone ]]; then
    kill "$phone" 2>/dev/null || true
    wait "$phone" || true
    echo "not serving: the viewer stopped" > "$VIEWER_PHONE_STATE"
    echo "The viewer stopped, and the phone listener with it." >&2
    osascript -e 'display notification "The phone listener is not serving: run just health" with title "Sessions viewer"' \
        || echo "The notification could not be shown." >&2
fi
