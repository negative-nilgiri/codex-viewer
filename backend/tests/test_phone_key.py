"""just phone-key and the listener's keychain read, with a fake `security` (workers have no keychain, F2334)."""

import json
import os
import pty
import select
import subprocess
import sys
from pathlib import Path

import pytest
from test_phone_vector import unb64

from session_viewer_backend.phone import key as phone_key

REPOSITORY = Path(__file__).resolve().parents[2]
GUARDS = ("CLAUDECODE", "HIVE_RUN_ID", "TMUX", "TMUX_PANE")
RELAY = "wss://relay.example.net"


def fake_bin(tmp_path, security_answer="", security_status=0):
    """A folder with fake security, tmux and qrencode that log their argv and stdin."""
    folder = tmp_path / "bin"
    folder.mkdir()
    for name, body in (
        (
            "security",
            f"sys.stdout.write({security_answer!r}); sys.exit({security_status})",
        ),
        ("tmux", "pass"),
        ("qrencode", "pass"),
    ):
        program = folder / name
        program.write_text(
            f"#!{sys.executable}\n"
            "import json, sys\n"
            f"with open({str(tmp_path / 'calls.jsonl')!r}, 'a') as log:\n"
            f"    log.write(json.dumps({{'program': {name!r}, 'argv': sys.argv[1:], 'stdin': sys.stdin.read() if not sys.stdin.isatty() else ''}}) + '\\n')\n"
            + body
            + "\n"
        )
        program.chmod(0o755)
    return folder


def calls(tmp_path):
    log = tmp_path / "calls.jsonl"
    return (
        [json.loads(line) for line in log.read_text().splitlines()]
        if log.exists()
        else []
    )


def environment(folder, **extra):
    clean = {name: value for name, value in os.environ.items() if name not in GUARDS}
    return {
        **clean,
        "PATH": f"{folder}:{clean['PATH']}",
        "VIEWER_PHONE_RELAY": RELAY,
        **extra,
    }


def phone_key_command():
    return [sys.executable, "-m", "session_viewer_backend.phone.key"]


@pytest.mark.parametrize(
    "extra, says",
    [
        ({"CLAUDECODE": "1"}, "inside Claude Code"),
        ({"HIVE_RUN_ID": "1312"}, "inside a hive run"),
        ({}, "only on a terminal"),
    ],
)
def test_phone_key_refuses_through_an_agent_or_without_a_terminal(
    tmp_path, extra, says
):
    """Each guard alone: the other variables are removed. Without a terminal too, the agent guards
    answer first, and with their own sentence."""
    folder = fake_bin(tmp_path)
    done = subprocess.run(
        phone_key_command(),
        env=environment(folder, **extra),
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert done.returncode == 1
    assert says in done.stderr
    assert done.stdout == ""
    assert calls(tmp_path) == []


def test_just_phone_key_refuses_without_a_terminal(tmp_path):
    folder = fake_bin(tmp_path)
    done = subprocess.run(
        ["just", "--justfile", str(REPOSITORY / "justfile"), "phone-key"],
        cwd=REPOSITORY,
        env=environment(folder),
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert done.returncode != 0
    assert "only on a terminal" in done.stderr
    assert calls(tmp_path) == []


def run_in_terminal(env, typed):
    """Runs phone-key on a pseudo-terminal, typing `typed` once it asks, and returns all it wrote."""
    try:
        pid, terminal = pty.fork()
    except OSError as error:
        pytest.skip(
            f"this environment has no pseudo-terminal ({error}); run it outside hive's sandbox"
        )
    if pid == 0:
        os.chdir(REPOSITORY / "backend")
        os.execve(sys.executable, phone_key_command(), env)
    output = b""
    sent = False
    while True:
        ready, _, _ = select.select([terminal], [], [], 20)
        if not ready:
            os.kill(pid, 9)
            break
        try:
            chunk = os.read(terminal, 4096)
        except OSError:
            break
        if not chunk:
            break
        output += chunk
        if not sent and b"Press Enter" in output:
            os.write(terminal, typed)
            sent = True
    os.waitpid(pid, 0)
    os.close(terminal)
    return output


def test_phone_key_stores_the_key_shows_it_once_then_clears(tmp_path):
    folder = fake_bin(tmp_path)
    output = run_in_terminal(
        environment(folder, TMUX="/tmp/fake,1,0", TMUX_PANE="%7"), b"\n"
    )
    shown = [
        line.strip() for line in output.decode().splitlines() if len(line.strip()) == 43
    ]
    assert len(shown) == 1
    key = shown[0]
    assert len(unb64(key)) == 32
    assert not key.startswith("-")
    assert output.count(key.encode()) == 1
    # The screen and the scrollback are cleared after Enter, and tmux's history of this pane.
    assert output.index(phone_key.CLEAR_SCREEN_AND_SCROLLBACK.encode()) > output.index(
        b"Press Enter"
    )
    security, qrencode, tmux = calls(tmp_path)
    assert security["program"] == "security"
    assert security["argv"] == ["-i"]
    assert (
        security["stdin"]
        == f"add-generic-password -U -s sessions-viewer.phone-app -a phone-app -w {key}\n"
    )
    # The pairing code holds exactly the relay URL and the key (docs/phone-api.md, "Pairing").
    assert qrencode == {
        "program": "qrencode",
        "argv": ["-t", "ANSIUTF8"],
        "stdin": f'{{"relay":"{RELAY}","key":"{key}"}}',
    }
    assert tmux == {
        "program": "tmux",
        "argv": ["clear-history", "-t", "%7"],
        "stdin": "",
    }


def test_phone_key_shows_nothing_when_the_keychain_refuses(tmp_path):
    folder = fake_bin(tmp_path, security_status=1)
    output = run_in_terminal(environment(folder), b"\n")
    assert b"could not be stored" in output
    assert not [
        line for line in output.decode().splitlines() if len(line.strip()) == 43
    ]


@pytest.mark.parametrize(
    "answer, status, expected",
    [
        ("AAECAwQFBgcICQoLDA0ODxAREhMUFRYXGBkaGxwdHh8\n", 0, bytes(range(32))),
        ("", 44, None),
        ("not a key\n", 0, None),
        ("AAECAwQFBgcICQoLDA0ODxAREhMUFRYXGBkaGxwdHg\n", 0, None),
    ],
)
def test_the_listener_reads_the_key_from_the_keychain(
    tmp_path, monkeypatch, answer, status, expected
):
    folder = fake_bin(tmp_path, security_answer=answer, security_status=status)
    monkeypatch.setenv("PATH", f"{folder}:{os.environ['PATH']}")
    assert phone_key.read_app_key() == expected
    assert calls(tmp_path)[0]["argv"] == [
        "find-generic-password",
        "-s",
        "sessions-viewer.phone-app",
        "-a",
        "phone-app",
        "-w",
    ]


def test_phone_key_in_process_stores_shows_once_and_clears(
    tmp_path, monkeypatch, capsys
):
    """The same path as on a terminal, with the terminal faked, for where no pty exists."""
    folder = fake_bin(tmp_path)
    for name in GUARDS:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("PATH", f"{folder}:{os.environ['PATH']}")
    monkeypatch.setenv("VIEWER_PHONE_RELAY", RELAY)
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True, raising=False)
    monkeypatch.setattr(sys.stdout, "isatty", lambda: True, raising=False)
    asked = []
    monkeypatch.setattr(
        "builtins.input", lambda prompt: asked.append(capsys.readouterr().out) or ""
    )
    assert phone_key.main() == 0
    before, after = asked[0], capsys.readouterr().out
    shown = [line.strip() for line in before.splitlines() if len(line.strip()) == 43]
    assert len(shown) == 1 and len(unb64(shown[0])) == 32
    assert after.startswith(phone_key.CLEAR_SCREEN_AND_SCROLLBACK)
    assert shown[0] not in after
    security, qrencode = calls(tmp_path)
    assert json.loads(qrencode["stdin"]) == {"relay": RELAY, "key": shown[0]}
    assert security["argv"] == ["-i"]
    assert (
        security["stdin"]
        == f"add-generic-password -U -s sessions-viewer.phone-app -a phone-app -w {shown[0]}\n"
    )


@pytest.mark.parametrize(
    "key, pressed", [(KeyboardInterrupt, "Ctrl-C"), (EOFError, "Ctrl-D")]
)
def test_phone_key_clears_the_screen_and_tmux_when_the_prompt_is_left(
    tmp_path, monkeypatch, capsys, key, pressed
):
    """F2440: leaving the prompt with Ctrl-C or Ctrl-D must not leave the key on screen."""
    folder = fake_bin(tmp_path)
    for name in GUARDS:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("PATH", f"{folder}:{os.environ['PATH']}")
    monkeypatch.setenv("VIEWER_PHONE_RELAY", RELAY)
    monkeypatch.setenv("TMUX", "/tmp/fake,1,0")
    monkeypatch.setenv("TMUX_PANE", "%7")
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True, raising=False)
    monkeypatch.setattr(sys.stdout, "isatty", lambda: True, raising=False)

    def leave(prompt):
        raise key()

    monkeypatch.setattr("builtins.input", leave)
    try:
        result = phone_key.main()
    except KeyboardInterrupt, EOFError:
        pytest.fail(
            f"{pressed} at the prompt escaped phone-key without clearing the screen"
        )
    assert result == 1
    output = capsys.readouterr().out
    key_line = next(
        line.strip() for line in output.splitlines() if len(line.strip()) == 43
    )
    assert output.rindex(phone_key.CLEAR_SCREEN_AND_SCROLLBACK) > output.index(key_line)
    security, qrencode, tmux = calls(tmp_path)
    assert tmux["argv"] == ["clear-history", "-t", "%7"]


@pytest.mark.parametrize(
    "relay, says",
    [
        (None, "VIEWER_PHONE_RELAY must be wss://"),
        ("ws://relay.example.net", "VIEWER_PHONE_RELAY must be wss://"),
    ],
)
def test_phone_key_makes_no_key_without_the_relay_for_its_pairing_code(
    tmp_path, monkeypatch, capsys, relay, says
):
    folder = fake_bin(tmp_path)
    for name in GUARDS:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("PATH", f"{folder}:{os.environ['PATH']}")
    if relay is None:
        monkeypatch.delenv("VIEWER_PHONE_RELAY", raising=False)
    else:
        monkeypatch.setenv("VIEWER_PHONE_RELAY", relay)
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True, raising=False)
    monkeypatch.setattr(sys.stdout, "isatty", lambda: True, raising=False)
    assert phone_key.main() == 1
    assert says in capsys.readouterr().err
    assert calls(tmp_path) == []


def test_phone_key_makes_no_key_without_qrencode(tmp_path, monkeypatch, capsys):
    folder = fake_bin(tmp_path)
    (folder / "qrencode").unlink()
    for name in GUARDS:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("PATH", f"{folder}:/usr/bin:/bin")
    monkeypatch.setenv("VIEWER_PHONE_RELAY", RELAY)
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True, raising=False)
    monkeypatch.setattr(sys.stdout, "isatty", lambda: True, raising=False)
    assert phone_key.main() == 1
    assert "needs qrencode" in capsys.readouterr().err
    assert calls(tmp_path) == []
