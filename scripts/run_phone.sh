#!/usr/bin/env bash
# Run the phone listener (docs/phone-api.md) for run_viewer.sh, apart from the viewer's servers:
# its exit never stops them. An exit nobody asked for (a refused start, a crash, a kill) leaves
# VIEWER_PHONE_STATE saying `not serving` and sends the owner a macOS notification. Its link to the
# relay reconnects by itself, but nothing restarts the process: just health fails until the owner
# does. Only one listener runs on the Mac: it holds a lock on the Mac secret's file, so a second one,
# from another run folder too, refuses to start. run_viewer.sh's exit trap stops it with TERM.
set -u
listener=
stopping=
trap 'stopping=yes; [[ -z $listener ]] || kill "$listener" 2>/dev/null; wait' TERM INT HUP
# Until the listener writes `serving` or why not, just up waits rather than read an old state.
echo starting > "$VIEWER_PHONE_STATE"
uv run --project backend --frozen python -m session_viewer_backend.phone &
listener=$!
wait "$listener"
status=$?
if [[ -n $stopping ]]; then exit 0; fi
# The listener names why when it can; a crash or a kill leaves `serving` or `starting` behind.
read -r word _ < "$VIEWER_PHONE_STATE" || word=
if [[ $word != not ]]; then
    echo "not serving: the listener exited with status $status" > "$VIEWER_PHONE_STATE"
fi
echo "The phone listener is not serving ($(<"$VIEWER_PHONE_STATE")); the viewer keeps running." >&2
osascript -e 'display notification "The phone listener is not serving: run just health" with title "Sessions viewer"' \
    || echo "The notification could not be shown." >&2
exit "$status"
