"""The app key (docs/phone-api.md, "The app key"): `just phone-key` makes it and stores it in the
login keychain; the listener reads it from there when it starts. The key never goes in an
argument, a file or a log.

Run `python -m session_viewer_backend.phone.key` in a plain terminal, never through an agent.
"""

import json
import logging
import os
import secrets
import shutil
import subprocess
import sys

from .wire import b64, unb64

logger = logging.getLogger(__name__)

SERVICE = "sessions-viewer.phone-app"
ACCOUNT = "phone-app"
CLEAR_SCREEN_AND_SCROLLBACK = "\033[H\033[2J\033[3J"


def read_app_key():
    """The app key's 32 bytes from the login keychain, or None."""
    try:
        found = subprocess.run(
            ["security", "find-generic-password", "-s", SERVICE, "-a", ACCOUNT, "-w"],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=10,
        )
    except (OSError, subprocess.TimeoutExpired) as failure:
        logger.error("security could not read the keychain: %s", type(failure).__name__)
        return None
    if found.returncode != 0:
        return None
    key = unb64(found.stdout.decode("ascii", "replace").strip())
    if key is None or len(key) != 32:
        logger.error(
            "The keychain item %s does not hold a 32-byte base64url key.", SERVICE
        )
        return None
    return key


def refusal(command="just phone-key"):
    """Why this command must not run here, or None (security review S5)."""
    if os.environ.get("CLAUDECODE"):
        return f"{command} refuses to run inside Claude Code: run it in a plain terminal, never through an agent."
    if os.environ.get("HIVE_RUN_ID"):
        return f"{command} refuses to run inside a hive run: run it in a plain terminal, never through an agent."
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        return f"{command} runs only on a terminal: run it in a plain terminal, never through an agent."
    return None


def main():
    reason = refusal()
    if reason:
        print(reason, file=sys.stderr)
        return 1
    from .relay import relay_address  # here: relay.py imports this module

    relay = os.environ.get("VIEWER_PHONE_RELAY", "")
    try:
        relay_address(relay)
    except ValueError as failure:
        print(
            f"The pairing code needs the relay: {failure} Set it in .env, then run just phone-key again.",
            file=sys.stderr,
        )
        return 1
    if not shutil.which("qrencode"):
        print(
            "The pairing code needs qrencode (brew install qrencode); no key was made.",
            file=sys.stderr,
        )
        return 1
    key = b64(secrets.token_bytes(32))
    while key.startswith("-"):
        # One word security -i cannot take for an option, so it needs no quoting.
        key = b64(secrets.token_bytes(32))
    # security -i reads its command from stdin, so the key never shows in ps.
    stored = subprocess.run(
        ["security", "-i"],
        input=f"add-generic-password -U -s {SERVICE} -a {ACCOUNT} -w {key}\n".encode(),
        capture_output=True,
    )
    if stored.returncode != 0 or stored.stderr.strip():
        print(
            "The key could not be stored in the login keychain; nothing was shown.",
            file=sys.stderr,
        )
        return 1
    print(
        "The app key and its pairing code, shown once. Scan the code with the app, then keep the key nowhere else:\n"
    )
    print(f"    {key}\n", flush=True)
    # The pairing code: exactly the relay URL and the key (docs/phone-api.md, "Pairing").
    pairing = json.dumps({"relay": relay, "key": key}, separators=(",", ":"))
    subprocess.run(["qrencode", "-t", "ANSIUTF8"], input=pairing.encode())
    print(
        "It is in the login keychain as",
        SERVICE + ". Restart the viewer (just restart) for the listener to use it.",
    )
    interrupted = False
    try:
        input(
            "Press Enter once the app has the key, to clear the screen and the scrollback: "
        )
    except KeyboardInterrupt, EOFError:
        # Ctrl-C or Ctrl-D: the key must not stay on screen either (F2440).
        interrupted = True
    finally:
        sys.stdout.write(CLEAR_SCREEN_AND_SCROLLBACK)
        sys.stdout.flush()
        if os.environ.get("TMUX"):
            pane = (
                ["-t", os.environ["TMUX_PANE"]] if os.environ.get("TMUX_PANE") else []
            )
            subprocess.run(["tmux", "clear-history", *pane])
    print("Cleared.")
    return 1 if interrupted else 0


if __name__ == "__main__":
    sys.exit(main())
