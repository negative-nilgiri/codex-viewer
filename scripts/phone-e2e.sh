#!/usr/bin/env bash
# SHE-1277: the phone listener's checks that hive's sandbox cannot run (ps, a pty, notifications,
# the Mac secret's real file). Run it from a clone of this repository, as the owner, in a plain
# terminal outside any sandbox, with frontend/node_modules installed, once just phone-key and
# just phone-relay-secret have run. It prints no secret and no key.
#
# PHONE_RELAY_BINARY names a built phone-relay (cargo build --release in its folder). The script
# runs it on 127.0.0.1:41892 as a local relay holding the Mac's own secret file, so nothing leaves
# the Mac. Its viewer is an instance of its own: its run folder is a new private folder under /tmp,
# so just up, down and health (scripts/viewer_pid.sh) see only it, and it serves on the spare
# ports 41890 and 41889. Only one phone listener runs on a Mac: while the live one runs, this
# instance's listener must refuse to start, and that is what it checks instead. At the end it
# checks that every viewer and phone listener that ran before it still runs.
set -u -o pipefail
cd "$(dirname "$0")/.."
mkdir -p data
pass=0 fail=0
ok() { echo "PASS $1"; pass=$((pass + 1)); }
no() { echo "FAIL $1"; fail=$((fail + 1)); }
check() { local name=$1; shift; if "$@" >/dev/null 2>&1; then ok "$name"; else no "$name"; fi; }

if [[ ! -x ${PHONE_RELAY_BINARY:-} ]]; then
    echo "Set PHONE_RELAY_BINARY to a built phone-relay (cargo build --release in its folder)." >&2
    exit 2
fi
# The listener's module alone, never session_viewer_backend.phone.key (an open just phone-key).
listener_pattern='session_viewer_backend[.]phone( |$)'
before=$(pgrep -f "scripts/[r]un_viewer.sh|$listener_pattern" | sort)
live=$(pgrep -f "$listener_pattern" | tr '\n' ' ')
dir=$(mktemp -d /tmp/phone-e2e.XXXXXX)
chmod 700 "$dir"
export VIEWER_RUN_DIR=$dir VIEWER_PORT=41890 VIEWER_API_PORT=41889
export VIEWER_PHONE_RELAY=ws://127.0.0.1:41892
# The justfile puts it in the run folder.
state=$dir/phone.state
relay=
start_relay() {
    PHONE_RELAY_ADDR=127.0.0.1:41892 PHONE_RELAY_MAC_SECRET_FILE=$HOME/.config/phone-relay/mac-secret \
        "$PHONE_RELAY_BINARY" >> "$dir/relay.log" 2>&1 &
    relay=$!
    sleep 1
}
# Up to 40 seconds: the next state comes within 30 (the link's longest wait between tries, 10 s,
# then 10 for the relay to accept the link and 10 for it to open the session).
state_says() { for _ in $(seq 80); do grep -q "^$1" "$state" 2>/dev/null && return 0; sleep 0.5; done; return 1; }
viewer_up() { curl --fail --silent --output /dev/null "http://127.0.0.1:$VIEWER_PORT/api/health"; }
cleanup() {
    [[ -z $relay ]] || kill "$relay" 2>/dev/null
    just --no-deps down >/dev/null 2>&1
    rm -rf "$dir"
}
trap cleanup EXIT

echo "== 1. The whole test suite, with the ps, pty and relay tests that skip in the sandbox"
(cd backend && uv run --frozen --group dev pytest -q -rs tests) > "$dir/pytest.log" 2>&1
status=$?
tail -n 8 "$dir/pytest.log"
if [[ $status == 0 ]]; then ok "backend tests"; else no "backend tests"; fi

start_relay
if [[ -n $live ]]; then
    echo "== 2. A phone listener already runs (PID $live): this instance's must refuse to start"
    just --no-deps up >/dev/null 2>&1
    check "state says another listener runs" grep -q '^not serving: another phone listener already runs' "$state"
    check "just health fails" bash -c '! just health'
    check "the viewer keeps running" viewer_up
    echo "   Sections 3 to 6 need no other listener: stop the live viewer (just down in its checkout) and run this again."
else
    echo "== 2. just up starts this instance's viewer and listener; the link opens; just health passes"
    check "just up" just --no-deps up
    check "just health" just health
    check "state says serving" grep -q '^serving [0-9]' "$state"
    check "the relay saw the Mac" grep -q 'side=mac connected' "$dir/relay.log"

    echo "== 3. The relay goes away: not serving, the viewer keeps running; it comes back: serving again"
    kill "$relay"
    wait "$relay" 2>/dev/null
    check "state says not serving" state_says 'not serving'
    check "just health fails" bash -c '! just health'
    check "the viewer keeps running" viewer_up
    start_relay
    check "serving again, with the same session" state_says serving
    check "just health" just health

    echo "== 4. A second listener on the Mac refuses to start"
    second=$(mktemp -d /tmp/phone-e2e-second.XXXXXX)
    VIEWER_PHONE_STATE=$second/phone.state uv run --project backend --frozen python -m session_viewer_backend.phone >/dev/null 2>&1
    check "it exits with status 2" test $? -eq 2
    check "its state says why" grep -q '^not serving: another phone listener already runs' "$second/phone.state"
    check "the first still serves" just health
    rm -rf "$second"

    echo "== 5. A listener killed with SIGKILL fails just health (N1)"
    listener=$(awk '{print $2}' "$state")
    kill -9 "$listener"
    sleep 2
    check "state no longer says serving" bash -c "! grep -q '^serving' '$state'"
    check "just health fails" bash -c '! just health'
    check "the viewer keeps running" viewer_up
    echo "   LOOK: a notification 'The phone listener is not serving: run just health' should have appeared."

    echo "== 6. just down stops the viewer, and a new just up serves again"
    check "just down" just --no-deps down
    check "just up" just --no-deps up
    check "just health" just health
    check "just down again" just --no-deps down
fi

echo "== 7. Every viewer and phone listener that ran before this script still runs"
for pid in $before; do
    check "process $pid still runs" kill -0 "$pid"
done

echo "$pass passed, $fail failed"
cat <<'EOF'
By hand, in a plain terminal (not through an agent):
- just phone-key and just phone-relay-secret refuse when piped (just phone-key | cat) and with
  CLAUDECODE=1 or HIVE_RUN_ID=1 set.
- Only when the owner wants a new app key (it replaces the one in the keychain, and the phone
  must scan the new code): just phone-key, then security find-generic-password -s
  sessions-viewer.phone-app -a phone-app (no -w) finds the item, and the terminal's scrollback is
  cleared after Enter.
- With the real .env and the owner's ask to restart: the phone app's requests are answered through
  the deployed relay (SHE-1277's live run).
EOF
exit $((fail > 0))
