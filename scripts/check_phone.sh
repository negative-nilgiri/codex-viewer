#!/usr/bin/env bash
# Exit 0 when the phone listener is not configured (saying which variables are missing when only
# some are set), or when it serves: the PID in VIEWER_PHONE_STATE
# is alive, and lsof shows that PID, and nothing else, listening on VIEWER_PHONE_PORT, on exactly
# the Mac's two tailnet addresses. The state file alone proves nothing: a killed listener leaves
# `serving` behind (docs/phone-api.md, N1). Otherwise say why, list what listens on the port, and
# exit 1. `just health` and `just up` run it after the viewer's own check; with `wait`, it first waits up
# to 40 seconds while the listener is starting (its binds retry for 30).
set -eu -o pipefail
missing=()
for name in VIEWER_PHONE_BIND VIEWER_PHONE_BIND6 VIEWER_PHONE_PEER VIEWER_PHONE_PEER6; do
    [[ -n ${!name:-} ]] || missing+=("$name")
done
if (( ${#missing[@]} == 4 )); then
    exit 0
fi
if (( ${#missing[@]} > 0 )); then
    # Some set, some not: run_viewer.sh starts no listener. Say which, by name only, never a value.
    echo "The phone listener is not configured, so it does not run: ${missing[*]} not set."
    exit 0
fi
port=$VIEWER_PHONE_PORT
fail() {
    echo "The phone listener is not serving: $1" >&2
    echo "Another program may hold port $port. Listening there:" >&2
    lsof -nP -iTCP:"$port" -sTCP:LISTEN >&2 || echo "nothing that lsof can see" >&2
    exit 1
}
if [[ ${1:-} == wait ]]; then
    for _ in $(seq 80); do
        [[ $(head -n 1 "$VIEWER_PHONE_STATE" 2>/dev/null) == starting ]] || break
        sleep 0.5
    done
fi
# Trusted only in this instance's run folder: the mode keeps out other users, hive's sandbox keeps
# workers out of ~/.hive (F2405, F2524).
if [[ $(stat -f '%u %Lp' "$(dirname "$VIEWER_PHONE_STATE")" 2>/dev/null) != "$(id -u) 700" ]]; then
    fail "its state file's folder $(dirname "$VIEWER_PHONE_STATE") is not yours with mode 0700."
fi
[[ -s $VIEWER_PHONE_STATE ]] || fail "it has no state file at $VIEWER_PHONE_STATE."
read -r word pid _ < "$VIEWER_PHONE_STATE" || true
if [[ $word != serving || ! $pid =~ ^[0-9]+$ ]]; then
    fail "its state file says '$(head -n 1 "$VIEWER_PHONE_STATE")'."
fi
kill -0 "$pid" 2>/dev/null || fail "its process $pid is gone."
expected=$(printf '%s\n' "$pid $VIEWER_PHONE_BIND:$port" "$pid [$VIEWER_PHONE_BIND6]:$port" | sort)
listening=$(lsof -nP -iTCP:"$port" -sTCP:LISTEN -F pn 2>/dev/null \
    | awk '/^p/ { pid = substr($0, 2) } /^n/ { print pid, substr($0, 2) }' | sort -u || true)
if [[ $listening != "$expected" ]]; then
    fail "process $pid is not alone listening on $VIEWER_PHONE_BIND and [$VIEWER_PHONE_BIND6] at port $port."
fi
# A PID reused after a crash or a reboot is not the listener.
[[ $(ps -o command= -p "$pid" 2>/dev/null) == *session_viewer_backend.phone* ]] \
    || fail "process $pid is not the phone listener."
