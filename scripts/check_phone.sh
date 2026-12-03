#!/usr/bin/env bash
# Exit 0 when the phone listener is not configured (VIEWER_PHONE_RELAY unset), or when it serves: its
# state file, in a folder of yours with mode 0700, says `serving` with a PID that is alive and is
# still the listener. The state file alone proves nothing: a killed listener leaves `serving`
# behind (docs/phone-api.md, N1). Otherwise say why and exit 1. `just health` and `just up` run it
# after the viewer's own check; with `wait`, it first waits up to 40 seconds while the listener is
# starting: its first state comes within 30 (the keychain read's 10-second timeout, then 10 for the
# relay to accept the link and 10 for it to open the session).
set -eu -o pipefail
[[ -n ${VIEWER_PHONE_RELAY:-} ]] || exit 0
fail() {
    echo "The phone listener is not serving: $1" >&2
    exit 1
}
if [[ ${1:-} == wait ]]; then
    for _ in $(seq 80); do
        [[ $(head -n 1 "$VIEWER_PHONE_STATE" 2>/dev/null) == starting ]] || break
        sleep 0.5
    done
fi
# Trusted only in this instance's run folder: the mode keeps out other users, hive's sandbox keeps
# workers out of ~/.hive (F2524).
if [[ $(stat -f '%u %Lp' "$(dirname "$VIEWER_PHONE_STATE")" 2>/dev/null) != "$(id -u) 700" ]]; then
    fail "its state file's folder $(dirname "$VIEWER_PHONE_STATE") is not yours with mode 0700."
fi
[[ -s $VIEWER_PHONE_STATE ]] || fail "it has no state file at $VIEWER_PHONE_STATE."
read -r word pid _ < "$VIEWER_PHONE_STATE" || true
if [[ $word != serving || ! $pid =~ ^[0-9]+$ ]]; then
    fail "its state file says '$(head -n 1 "$VIEWER_PHONE_STATE")'."
fi
kill -0 "$pid" 2>/dev/null || fail "its process $pid is gone."
# A PID reused after a crash or a reboot is not the listener.
[[ $(ps -o command= -p "$pid" 2>/dev/null) == *session_viewer_backend.phone* ]] \
    || fail "process $pid is not the phone listener."
