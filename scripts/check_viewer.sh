#!/usr/bin/env bash
# Exit 0 when this viewer is up: its own vite preview is the only process listening on
# 127.0.0.1:VIEWER_PORT, it answers 401 asking for the token, and the backend answers on its socket.
# Otherwise say why on stderr and exit 1. `just health` and `just up` (so `just tailscale-serve`) run it.
# A worker may hold the TCP port while the viewer is down (F2382): nothing sent there carries a
# credential, and the PID check keeps tailscale serve from being pointed at a worker (SHE-1100 D2).
# The token goes only over the socket, under ~/.hive, which only the owner's processes reach.
set -eu -o pipefail
# run_viewer.sh writes it next to the socket, where workers cannot write.
pid_file="$(dirname "$VIEWER_API_SOCKET")/vite.pid"
listeners=$(lsof -nP -iTCP@127.0.0.1:"$VIEWER_PORT" -sTCP:LISTEN -t 2>/dev/null | sort -u || true)
if [[ -z $listeners ]]; then
    echo "Nothing listens on 127.0.0.1:$VIEWER_PORT." >&2
    exit 1
fi
if [[ ! -s $pid_file || $listeners != "$(<"$pid_file")" ]]; then
    echo "127.0.0.1:$VIEWER_PORT is held by process $(echo $listeners), not by this viewer's vite preview ($pid_file): sending it nothing." >&2
    exit 1
fi
answer=$(curl --silent --output /dev/null --write-out '%{http_code} %header{www-authenticate}' "http://127.0.0.1:$VIEWER_PORT/api/health" || true)
if [[ $answer != '401 Bearer' ]]; then
    echo "The viewer on port $VIEWER_PORT did not ask for its token (got '$answer')." >&2
    exit 1
fi
# The token goes in a curl config on stdin, so it never shows in ps.
if ! printf 'header = "Authorization: Bearer %s"\n' "$(<"$VIEWER_TOKEN_FILE")" \
    | curl --config - --unix-socket "$VIEWER_API_SOCKET" --fail --silent --output /dev/null http://127.0.0.1/api/health; then
    echo "The backend isn't answering on $VIEWER_API_SOCKET." >&2
    exit 1
fi
