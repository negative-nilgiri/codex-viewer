#!/usr/bin/env bash
# SHE-1138: the phone listener's checks that hive's sandbox cannot run (the Mac's real tailnet
# addresses, ps, a pty, notifications). Run it from a clone of this repository, as the
# owner, in a plain terminal outside any sandbox, with Tailscale up and frontend/node_modules
# installed. It prints no address.
#
# It never touches another viewer. Its viewer is an instance of its own: its run folder (PID file
# and phone state) is a new private folder under /tmp, so just up, down and health
# (scripts/viewer_pid.sh) see only it, and it serves on the spare ports 41890 and 41889. Its
# listener uses the spare port 41891, never 41730-41732, and pins made-up phone addresses, so no
# device can reach it. At the end it checks that every viewer and phone listener that ran before
# it still runs.
set -u -o pipefail
cd "$(dirname "$0")/.."
mkdir -p data
pass=0 fail=0
ok() { echo "PASS $1"; pass=$((pass + 1)); }
no() { echo "FAIL $1"; fail=$((fail + 1)); }
check() { local name=$1; shift; if "$@" >/dev/null 2>&1; then ok "$name"; else no "$name"; fi; }

before=$(pgrep -f 'scripts/[r]un_viewer.sh|session_viewer_backend[.]phone' | sort)
dir=$(mktemp -d /tmp/phone-e2e.XXXXXX)
chmod 700 "$dir"
export VIEWER_RUN_DIR=$dir VIEWER_PORT=41890 VIEWER_API_PORT=41889
export VIEWER_PHONE_BIND=$(tailscale ip -4) VIEWER_PHONE_BIND6=$(tailscale ip -6)
export VIEWER_PHONE_PEER=100.64.0.77 VIEWER_PHONE_PEER6=fd7a:115c:a1e0::77 VIEWER_PHONE_PORT=41891
# The justfile puts it in the run folder.
state=$dir/phone.state
squatters=()
viewer_up() { curl --fail --silent --output /dev/null "http://127.0.0.1:$VIEWER_PORT/api/health"; }
cleanup() {
    for pid in "${squatters[@]}"; do kill "$pid" 2>/dev/null; done
    just --no-deps down >/dev/null 2>&1
    rm -rf "$dir"
}
trap cleanup EXIT

# Holds port 41891 on the given addresses until killed; its PID is then in $squatter. Called in
# this shell, never inside $(...), which would wait for it.
squat() {
    python3 -c '
import socket, sys, time
held = []
for a in sys.argv[1:]:
    s = socket.socket(socket.AF_INET6 if ":" in a else socket.AF_INET)
    s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    s.bind((a, 41891)); s.listen(); held.append(s)
time.sleep(600)' "$@" >/dev/null 2>&1 &
    squatter=$!
    squatters+=("$squatter")
    sleep 0.5
}

echo "== 1. The whole test suite, with the pty, ps and Unix socket tests that skip in the sandbox"
(cd backend && uv run --frozen --group dev pytest -q -rs tests) > "$dir/pytest.log" 2>&1
status=$?
tail -n 8 "$dir/pytest.log"
if [[ $status == 0 ]]; then ok "backend tests"; else no "backend tests"; fi

echo "== 2. just up starts this instance's viewer and listener; just health passes"
check "just up" just --no-deps up
check "just health" just health
check "state says serving" grep -q '^serving [0-9]' "$state"

echo "== 3. A second bind on either tailnet address fails whatever its options (S2)"
check "second binds refused" python3 -c '
import errno, os, socket
for a in (os.environ["VIEWER_PHONE_BIND"], os.environ["VIEWER_PHONE_BIND6"]):
    for opts in ((), (socket.SO_REUSEADDR,), (socket.SO_REUSEPORT,), (socket.SO_REUSEADDR, socket.SO_REUSEPORT)):
        s = socket.socket(socket.AF_INET6 if ":" in a else socket.AF_INET)
        for o in opts: s.setsockopt(socket.SOL_SOCKET, o, 1)
        try:
            s.bind((a, 41891)); raise SystemExit("bound " + str(opts))
        except OSError as e:
            assert e.errno == errno.EADDRINUSE, e
'

echo "== 4. Local connections to the Mac's own tailnet addresses are closed at accept (N2, T7)"
# 20 silent connections from this Mac to the listener at address $1, each closed at once.
closed_at_accept() {
    python3 -c '
import socket, sys
conns = [socket.create_connection((sys.argv[1], 41891), timeout=3) for _ in range(20)]
for c in conns:
    try: assert c.recv(1) == b""
    except ConnectionResetError: pass
' "$1"
}
check "IPv4: 20 silent local connections closed at once" closed_at_accept "$VIEWER_PHONE_BIND"
# Some Macs cannot connect to their own tailnet IPv6 address at all, even to a plain listener
# (F2430). Then no local process can reach the listener there either, so N2 cannot happen on IPv6.
python3 -c '
import os, socket, sys
address = os.environ["VIEWER_PHONE_BIND6"]
try:
    plain = socket.socket(socket.AF_INET6)
    plain.bind((address, 41892))
    plain.listen()
except OSError:
    sys.exit(2)
try:
    socket.create_connection((address, 41892), timeout=3).close()
except OSError:
    sys.exit(1)
'
case $? in
    0) check "IPv6: 20 silent local connections closed at once" closed_at_accept "$VIEWER_PHONE_BIND6" ;;
    1) echo "SKIP IPv6: this Mac cannot connect to its own tailnet IPv6 address, even to a plain listener on port 41892, so no local process can reach the listener there and N2 cannot happen on IPv6." ;;
    *) no "IPv6 probe: could not listen on port 41892 to test it" ;;
esac
check "still serving after them" just health
check "nothing on loopback" bash -c '! curl --silent --max-time 3 http://127.0.0.1:41891/phone/v1/overview'

echo "== 5. A listener killed with SIGKILL fails just health, even with a squatter on its port (N1)"
listener=$(awk '{print $2}' "$state")
kill -9 "$listener"
sleep 2
check "state no longer says serving" bash -c "! grep -q '^serving' '$state'"
check "just health fails" bash -c '! just health'
squat "$VIEWER_PHONE_BIND" "$VIEWER_PHONE_BIND6"
output=$(just health 2>&1)
status=$?
check "just health fails with a squatter" test "$status" -ne 0
check "it names the squatter's PID" grep -q "$squatter" <<<"$output"
check "the viewer keeps running" viewer_up
echo "   LOOK: a notification 'The phone listener is not serving: run just health' should have appeared."
kill "$squatter"

echo "== 6. A held port: just up fails after the binds' 30 s, names the holder, the viewer keeps running"
check "just down" just --no-deps down
squat "$VIEWER_PHONE_BIND"
output=$(just --no-deps up 2>&1)
status=$?
check "just up fails" test "$status" -ne 0
check "state says the port is held" grep -q '^not serving: the port is held' "$state"
check "just up names the squatter's PID" grep -q "$squatter" <<<"$output"
check "the viewer keeps running" viewer_up
echo "   LOOK: a notification should have appeared again (whether it shows from just up's nohup job is the point)."
kill "$squatter"

echo "== 7. just down stops the listener with this instance's viewer"
check "just down" just --no-deps down
check "port free after down" bash -c '! lsof -nP -iTCP:41891 -sTCP:LISTEN'

echo "== 8. Every viewer and phone listener that ran before this script still runs"
for pid in $before; do
    check "process $pid still runs" kill -0 "$pid"
done

echo "$pass passed, $fail failed"
cat <<'EOF'
By hand, in a plain terminal (not through an agent):
- just phone-key refuses when piped (just phone-key | cat) and with CLAUDECODE=1 or HIVE_RUN_ID=1 set.
- Only when the owner wants a new app key (it replaces the one in the keychain): just phone-key,
  then security find-generic-password -s sessions-viewer.phone-app -a phone-app (no -w) finds the
  item, and the terminal's scrollback is cleared after Enter.
- With the real .env and the owner's ask to restart: the phone app's requests are answered (SHE-1140).
EOF
exit $((fail > 0))
