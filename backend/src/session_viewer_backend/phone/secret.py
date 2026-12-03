"""The Mac secret, which opens the pair's session on the relay's /v1/mac (docs/phone-api.md, "Which
process runs the listener"; F2937). It lives in ~/.config/phone-relay/mac-secret, the file mode 600
in a folder of mode 700, both the owner's. `just phone-relay-secret` writes it from a prompt with no
echo; the listener reads it when it starts. Nothing prints it.

Run `python -m session_viewer_backend.phone.secret` in a plain terminal, never through an agent.
"""

import fcntl
import getpass
import os
import stat
import sys
from pathlib import Path

from .key import refusal

RELATIVE = Path(".config/phone-relay/mac-secret")
SHOWN = "~/.config/phone-relay/mac-secret"
# The relay refuses a secret shorter than this (phone-relay's main.rs, MIN_SECRET).
MIN_LENGTH = 32


class SecretError(Exception):
    """Why the secret cannot be used: a fixed sentence, never the value."""


def private(info, kind, mode):
    return kind(info.st_mode) and info.st_uid == os.getuid() and stat.S_IMODE(info.st_mode) == mode


def read_mac_secret(home):
    """(the secret, the open file's descriptor). The file stays open under an exclusive lock, so a
    second listener on this Mac refuses to start (SHE-1277): keep the descriptor for the process's
    life, and the lock goes with it, even on SIGKILL."""
    path = home / RELATIVE
    # The folder is opened, then checked and used through the same descriptor: it cannot be
    # swapped between the check and the file's open.
    try:
        folder = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    except FileNotFoundError:
        raise SecretError(f"there is no {SHOWN}: run just phone-relay-secret.") from None
    except OSError:
        raise SecretError(f"{path.parent} must be your folder, with mode 700.") from None
    try:
        if not private(os.fstat(folder), stat.S_ISDIR, 0o700):
            raise SecretError(f"{path.parent} must be your folder, with mode 700.")
        try:
            descriptor = os.open(path.name, os.O_RDONLY | os.O_NOFOLLOW, dir_fd=folder)
        except FileNotFoundError:
            raise SecretError(f"there is no {SHOWN}: run just phone-relay-secret.") from None
        except OSError:
            raise SecretError(f"{SHOWN} cannot be opened: it must be your file.") from None
    finally:
        os.close(folder)
    try:
        if not private(os.fstat(descriptor), stat.S_ISREG, 0o600):
            raise SecretError(f"{SHOWN} must be your file, with mode 600.")
        try:
            fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise SecretError("another phone listener already runs on this Mac.") from None
        data = os.read(descriptor, 64 * 1024)
        try:
            secret = data.decode().removesuffix("\n")
        except UnicodeDecodeError:
            raise SecretError(f"{SHOWN} is not UTF-8 text.") from None
        if not secret:
            raise SecretError(f"{SHOWN} is empty: run just phone-relay-secret.")
    except BaseException:
        os.close(descriptor)
        raise
    return secret, descriptor


def write_mac_secret(home, secret):
    """Writes the file, creating the folder with mode 700 and the file with mode 600 first."""
    path = home / RELATIVE
    path.parent.parent.mkdir(parents=True, exist_ok=True)
    try:
        path.parent.mkdir(mode=0o700)
    except FileExistsError:
        pass
    if not private(os.lstat(path.parent), stat.S_ISDIR, 0o700):
        raise SecretError(f"{path.parent} must be your folder, with mode 700.")
    descriptor = os.open(
        path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600
    )
    try:
        # A file left from before keeps its mode through O_CREAT: set it before writing.
        os.fchmod(descriptor, 0o600)
        os.write(descriptor, secret.encode() + b"\n")
    finally:
        os.close(descriptor)


def main():
    reason = refusal("just phone-relay-secret")
    if reason:
        print(reason, file=sys.stderr)
        return 1
    try:
        secret = getpass.getpass("The Mac secret (not shown as you type): ").strip()
    except KeyboardInterrupt, EOFError:
        print("\nNothing was written.", file=sys.stderr)
        return 1
    if len(secret) < MIN_LENGTH:
        print(
            f"The relay takes a secret of at least {MIN_LENGTH} characters; nothing was written.",
            file=sys.stderr,
        )
        return 1
    try:
        write_mac_secret(Path.home(), secret)
    except (SecretError, OSError) as failure:
        print(f"Nothing usable was written: {failure}", file=sys.stderr)
        return 1
    print(f"Written to {SHOWN}. Restart the viewer (just restart) for the listener to use it.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
