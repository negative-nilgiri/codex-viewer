set dotenv-load := true
set shell := ["bash", "-eu", "-o", "pipefail", "-c"]

# Browser port and API port; override either in .env.
export VIEWER_PORT := env_var_or_default("VIEWER_PORT", "41730")
export VIEWER_API_PORT := env_var_or_default("VIEWER_API_PORT", "41731")

# Backend settings. Recipes run from this directory, so relative paths start here.
export VIEWER_DATABASE := "data/viewer.sqlite3"
export VIEWER_SOURCES_FILE := "config/sources.toml"
export VIEWER_SESSION_METADATA_FILE := env_var_or_default("VIEWER_METADATA_ROOT", "metadata") / "session_metadata.json"
export VIEWER_BOOKMARKS_DIRECTORY := "bookmarks"
export VIEWER_ARCHIVES_DIRECTORY := env_var_or_default("VIEWER_ARCHIVES_ROOT", "archives")
export VIEWER_DOCUMENTS_DIRECTORY := env_var_or_default("VIEWER_DOCUMENTS_ROOT", "documents")
export VIEWER_DECK := env_var_or_default("VIEWER_DECK", home_directory() / ".cargo/bin/deck")
# The viewer's run folder (mode 0700, made by run_viewer.sh): one per instance. It holds viewer.pid, by which
# up, down and health find this instance only, and the phone listener's state (F2413, F2426). Workers cannot
# forge either under ~/.hive, which hive's sandbox denies them; the mode keeps out other users only (F2524).
# Absolute, because recipes and scripts share it. Empty counts as unset: absolute_path("") would make the
# checkout itself the run folder.
export VIEWER_RUN_DIR := absolute_path(if env_var_or_default("VIEWER_RUN_DIR", "") == "" { home_directory() / ".hive/viewer" } else { env_var("VIEWER_RUN_DIR") })
# The iPhone app's listener (docs/phone-api.md) dials the relay that .env names in VIEWER_PHONE_RELAY, and runs
# only when it is set. It listens on no port.
export VIEWER_PHONE_STATE := VIEWER_RUN_DIR / "phone.state"
export VIEWER_HIVE := env_var_or_default("VIEWER_HIVE", home_directory() / ".cargo/bin/hive")
export VIEWER_CLAUDE := env_var_or_default("VIEWER_CLAUDE", home_directory() / ".local/bin/claude")

# List the available commands.
default:
    @just --list

# Create missing local configuration and install frontend dependencies, without overwriting anything.
setup:
    #!/usr/bin/env bash
    set -eu
    if [[ ! -f .env ]]; then
        cp .env.example .env
        echo "Created .env."
    fi
    if [[ ! -f config/sources.toml ]]; then
        cp config/sources.example.toml config/sources.toml
        echo "Created config/sources.toml; set its source paths before starting."
    fi
    metadata_root="${VIEWER_METADATA_ROOT:-./metadata}"
    mkdir -p data bookmarks "$metadata_root" "${VIEWER_ARCHIVES_ROOT:-./archives}" "${VIEWER_DOCUMENTS_ROOT:-./documents}"
    if [[ ! -f "$metadata_root/session_metadata.json" ]]; then
        if [[ -f config/session_metadata.json ]]; then
            mv config/session_metadata.json "$metadata_root/session_metadata.json"
            echo "Migrated session titles to $metadata_root/session_metadata.json."
        else
            cp config/session_metadata.example.json "$metadata_root/session_metadata.json"
            echo "Created $metadata_root/session_metadata.json."
        fi
    fi
    if [[ ! -d frontend/node_modules ]]; then
        echo "Installing frontend dependencies..."
        npm --prefix frontend ci --silent
    fi

# Make the iPhone app's key and store it in the login keychain (docs/phone-api.md). In a plain terminal only, never through an agent.
phone-key:
    @uv run --project backend --frozen python -m session_viewer_backend.phone.key

# Write the Mac secret for the relay to ~/.config/phone-relay/mac-secret from a prompt with no echo. In a plain terminal only, never through an agent.
phone-relay-secret:
    @uv run --project backend --frozen python -m session_viewer_backend.phone.secret

# Build the frontend into frontend/dist.
build:
    @npm --prefix frontend run build

# Build the frontend, then run the viewer in this terminal until Ctrl-C.
[no-exit-message]
serve: setup build
    @scripts/run_viewer.sh

# Build the frontend, then start the viewer in the background (log: data/viewer.log).
[no-exit-message]
up: setup
    #!/usr/bin/env bash
    set -eu
    healthy() { curl --fail --silent --output /dev/null "http://127.0.0.1:$VIEWER_PORT/api/health"; }
    # Only this instance's viewer counts (its PID file in VIEWER_RUN_DIR), never another viewer on the Mac.
    if pid=$(scripts/viewer_pid.sh); then
        if healthy; then
            echo "The viewer is already running. Use just restart to rebuild and restart it."
            scripts/check_phone.sh || { echo "The phone listener isn't serving; the viewer keeps running. Its state says why; then just restart." >&2; exit 1; }
            exit 0
        fi
        echo "This viewer's run_viewer.sh (PID $pid) runs but isn't answering on port $VIEWER_PORT. Stop it with just down before starting." >&2
        exit 1
    fi
    echo "Building the frontend..."
    if ! npm --prefix frontend run build > data/viewer.log 2>&1; then
        tail -n 20 data/viewer.log >&2
        echo "The frontend build failed. The full output is in data/viewer.log." >&2
        exit 1
    fi
    nohup scripts/run_viewer.sh >> data/viewer.log 2>&1 &
    pid=$!
    # Wait up to a minute, but stop waiting as soon as the script exits (for example, a port is taken).
    for _ in $(seq 120); do
        if ! kill -0 "$pid" 2>/dev/null || healthy; then break; fi
        sleep 0.5
    done
    if kill -0 "$pid" 2>/dev/null && healthy; then
        echo "The viewer is up on http://127.0.0.1:$VIEWER_PORT"
        if ! scripts/check_phone.sh wait; then
            echo "The phone listener isn't serving; the viewer keeps running. Its state says why; then just restart." >&2
            exit 1
        fi
        exit 0
    fi
    kill "$pid" 2>/dev/null || true
    tail -n 20 data/viewer.log >&2
    echo "The viewer didn't start. The full log is in data/viewer.log." >&2
    exit 1

# Stop this instance's viewer (the one whose PID is in VIEWER_RUN_DIR), whether it was started by up or serve.
[no-exit-message]
down:
    #!/usr/bin/env bash
    set -eu
    if ! pid=$(scripts/viewer_pid.sh); then
        echo "The viewer isn't running."
        exit 0
    fi
    # || true: it may have exited since; the loop below sees it gone.
    kill "$pid" 2>/dev/null || true
    for _ in $(seq 50); do
        # Not kill -0, which also succeeds on an exited process its parent has not reaped yet (a zombie).
        if ! scripts/viewer_pid.sh >/dev/null; then
            echo "The viewer is stopped."
            exit 0
        fi
        sleep 0.2
    done
    # kill -9 of run_viewer.sh alone would orphan what it started: uvicorn, vite and the phone listener.
    descendants() { local child; for child in $(pgrep -P "$1"); do echo "$child"; descendants "$child"; done; }
    echo "The viewer (run_viewer.sh, PID $pid) didn't stop within 10 seconds. Stop it and what it started with: kill -9 $pid $(descendants "$pid" | tr '\n' ' ')" >&2
    exit 1

# Rebuild the frontend and restart the viewer in the background.
restart: down up

# Follow the log of the viewer started by up.
logs:
    @tail -n 100 -f data/viewer.log

# Open the viewer in the default browser.
open:
    open "http://127.0.0.1:$VIEWER_PORT"

# Serve the running viewer to the tailnet over plain HTTP (the tailnet has no HTTPS certificates).
tailscale-serve: viewer-health
    @tailscale serve --bg --http=80 "$VIEWER_PORT"

# Check that this instance's viewer runs and answers on its port, then its phone listener.
[no-exit-message]
health: viewer-health
    @scripts/check_phone.sh || { echo "The phone listener isn't serving; the viewer keeps running. Its state says why; then just restart." >&2; exit 1; }

alias status := health

# The viewer alone (its PID file, then its port). tailscale-serve needs only it: the phone listener's
# state never stops the viewer, nor serving it (F2413, F2441).
[no-exit-message]
[private]
viewer-health:
    @scripts/viewer_pid.sh >/dev/null || { echo "This viewer isn't running (no live run_viewer.sh in $VIEWER_RUN_DIR/viewer.pid). Start it with: just up" >&2; exit 1; }
    @curl --fail --silent --output /dev/null "http://127.0.0.1:$VIEWER_PORT/api/health" || { echo "The viewer isn't answering on port $VIEWER_PORT. Start it with: just up" >&2; exit 1; }
    @echo "The viewer is up on http://127.0.0.1:$VIEWER_PORT"

# List configured source labels, adapters, paths, and whether each path exists.
sources:
    @uv run --project backend --frozen viewer sources

# Discover sessions from every configured source.
discover:
    @uv run --project backend --frozen viewer discover

# Discover sessions from one configured source.
discover-source source:
    @uv run --project backend --frozen viewer discover {{quote(source)}}

# Incrementally index one session (full UUID or unique prefix).
sync source session:
    @uv run --project backend --frozen viewer sync {{quote(source)}} {{quote(session)}}

# Export the currently indexed messages from one session to durable archive JSONL.
archive source session:
    @uv run --project backend --frozen viewer archive {{quote(source)}} {{quote(session)}}

# Run all focused backend and frontend checks.
test: test-backend test-frontend

# The gate (hive check <sha> -- just check), in a fresh checkout too: the frontend's dependencies when missing, then just test (the relay link tests skip without PHONE_RELAY_BINARY).
check: frontend-dependencies test

# Install the frontend's dependencies when they are missing, as setup does, without the rest of setup.
[private]
frontend-dependencies:
    @[[ -d frontend/node_modules ]] || npm --prefix frontend ci --silent

# Run the backend tests.
test-backend:
    @cd backend && uv run --frozen --group dev pytest -q

# Run frontend lint and the production build.
test-frontend:
    @npm --prefix frontend run lint
    @npm --prefix frontend run build

# List custom session titles.
title-list:
    ./scripts/session_title.py list

# Set a custom title: just title-set SESSION_ID "Readable title"
title-set session title:
    ./scripts/session_title.py set {{quote(session)}} {{quote(title)}}

# Remove a custom title.
title-remove session:
    ./scripts/session_title.py remove {{quote(session)}}

# Count visible messages in a JSONL transcript using automatic format detection.
count transcript:
    ./scripts/count_session_messages.py {{quote(transcript)}}

# Count visible messages using an explicit archive, codex, or claude adapter.
count-as adapter transcript:
    ./scripts/count_session_messages.py --adapter {{quote(adapter)}} {{quote(transcript)}}
