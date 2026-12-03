"""scripts/check_phone.sh (just health's phone check) and scripts/run_phone.sh (its supervisor).
osascript and, where said, uv are faked."""

import os
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

REPOSITORY = Path(__file__).resolve().parents[2]
NOTIFICATION = 'display notification "The phone listener is not serving: run just health" with title "Sessions viewer"'


def environment(tmp_path, **extra):
    tmp_path.chmod(0o700)
    return {
        **os.environ,
        "VIEWER_PHONE_RELAY": "wss://relay.example.net",
        "VIEWER_PHONE_STATE": str(tmp_path / "phone.state"),
        **extra,
    }


def holder(name="session_viewer_backend.phone"):
    """A process whose command line holds name: the listener's module by default, as
    check_phone.sh looks for."""
    process = subprocess.Popen(
        [sys.executable, "-c", "print('ready', flush=True)\nimport time\ntime.sleep(60)", name],
        stdout=subprocess.PIPE,
        text=True,
    )
    assert process.stdout.readline() == "ready\n"
    return process


def check(tmp_path, *arguments, **extra):
    return subprocess.run(
        [str(REPOSITORY / "scripts" / "check_phone.sh"), *arguments],
        env=environment(tmp_path, **extra),
        capture_output=True,
        text=True,
        timeout=60,
    )


def needs_ps():
    """check_phone.sh reads the PID's command with ps, which hive's sandbox refuses."""
    try:
        subprocess.run(
            ["ps", "-o", "command=", "-p", str(os.getpid())],
            capture_output=True,
            check=True,
        )
    except (OSError, subprocess.CalledProcessError) as error:
        pytest.skip(
            f"this environment refuses ps ({error}); run it outside hive's sandbox"
        )


@pytest.fixture
def stop():
    processes = []
    yield processes.append
    for process in processes:
        process.kill()
        process.wait()


def test_nothing_to_check_when_the_listener_is_not_configured(tmp_path):
    done = check(tmp_path, VIEWER_PHONE_RELAY="")
    assert (done.returncode, done.stdout, done.stderr) == (0, "", "")


def test_the_listener_serving_passes(tmp_path, stop):
    needs_ps()
    listener = holder()
    stop(listener)
    (tmp_path / "phone.state").write_text(f"serving {listener.pid}\n")
    done = check(tmp_path)
    assert done.returncode == 0, done.stderr


def test_a_stale_state_file_fails(tmp_path):
    """N1: the listener killed with SIGKILL leaves `serving` behind."""
    listener = holder()
    (tmp_path / "phone.state").write_text(f"serving {listener.pid}\n")
    listener.send_signal(signal.SIGKILL)
    listener.wait()
    done = check(tmp_path)
    assert done.returncode == 1
    assert f"its process {listener.pid} is gone" in done.stderr


def test_a_pid_that_is_not_the_listener_fails(tmp_path, stop):
    """The PID of a crashed listener, reused by another program."""
    needs_ps()
    other = holder(name="something-else")
    stop(other)
    (tmp_path / "phone.state").write_text(f"serving {other.pid}\n")
    done = check(tmp_path)
    assert done.returncode == 1
    assert f"process {other.pid} is not the phone listener" in done.stderr


def test_a_state_file_in_a_folder_others_can_write_is_not_trusted(tmp_path, stop):
    listener = holder()
    stop(listener)
    shared = tmp_path / "shared"
    shared.mkdir()
    shared.chmod(0o755)
    (shared / "phone.state").write_text(f"serving {listener.pid}\n")
    done = check(tmp_path, VIEWER_PHONE_STATE=str(shared / "phone.state"))
    assert done.returncode == 1
    assert "is not yours with mode 0700" in done.stderr


@pytest.mark.parametrize(
    "state",
    [
        "not serving: the relay refused the Mac secret.\n",
        "",
        "starting\n",
        "serving x\n",
    ],
)
def test_a_state_other_than_serving_fails_with_it(tmp_path, state):
    (tmp_path / "phone.state").write_text(state)
    done = check(tmp_path)
    assert done.returncode == 1
    assert "The phone listener is not serving" in done.stderr
    if state.startswith("not serving"):
        assert "says 'not serving: the relay refused the Mac secret.'" in done.stderr


def test_wait_waits_while_the_listener_starts(tmp_path, stop):
    needs_ps()
    listener = holder()
    stop(listener)
    state = tmp_path / "phone.state"
    state.write_text("starting\n")
    threading.Timer(1.0, lambda: state.write_text(f"serving {listener.pid}\n")).start()
    assert check(tmp_path).returncode == 1
    done = check(tmp_path, "wait")
    assert done.returncode == 0, done.stderr


def fake_programs(tmp_path, uv_body=None):
    """osascript that logs its arguments, and, given a body, a uv standing in for the listener."""
    folder = tmp_path / "bin"
    folder.mkdir()
    (folder / "osascript").write_text(
        f'#!/bin/sh\nprintf "%s\\n" "$@" >> {tmp_path / "notified"}\n'
    )
    if uv_body:
        (folder / "uv").write_text("#!/bin/sh\n" + uv_body)
    for program in folder.iterdir():
        program.chmod(0o755)
    return f"{folder}:{os.environ['PATH']}"


def run_phone(tmp_path, path):
    return subprocess.Popen(
        [str(REPOSITORY / "scripts" / "run_phone.sh")],
        cwd=REPOSITORY,
        env=environment(tmp_path, PATH=path, VIEWER_PHONE_RELAY="ws://relay.example.net"),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )


def wait_for(state, word):
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        if state.exists() and state.read_text().startswith(word):
            return state.read_text()
        time.sleep(0.05)
    raise AssertionError(f"{state} never said {word}")


def test_a_listener_that_refuses_to_start_is_notified_with_its_reason(tmp_path):
    """The real listener, through uv: a relay address other than wss:// is refused at once."""
    path = fake_programs(tmp_path)
    process = run_phone(tmp_path, path)
    _, stderr = process.communicate(timeout=120)
    assert process.returncode == 2
    state = (tmp_path / "phone.state").read_text()
    assert state.startswith("not serving: VIEWER_PHONE_RELAY must be wss://")
    assert "the viewer keeps running" in stderr
    assert (tmp_path / "notified").read_text() == f"-e\n{NOTIFICATION}\n"


def test_a_killed_listener_is_marked_not_serving_and_notified(tmp_path):
    path = fake_programs(
        tmp_path, 'echo "serving $$" > "$VIEWER_PHONE_STATE"\nexec sleep 60\n'
    )
    process = run_phone(tmp_path, path)
    state = tmp_path / "phone.state"
    pid = int(wait_for(state, "serving").split()[1])
    os.kill(pid, signal.SIGKILL)
    process.communicate(timeout=30)
    assert process.returncode == 137
    assert state.read_text() == "not serving: the listener exited with status 137\n"
    assert (tmp_path / "notified").read_text() == f"-e\n{NOTIFICATION}\n"


def test_a_stop_asked_by_run_viewer_is_not_notified(tmp_path):
    path = fake_programs(
        tmp_path, 'echo "serving $$" > "$VIEWER_PHONE_STATE"\nexec sleep 60\n'
    )
    process = run_phone(tmp_path, path)
    state = tmp_path / "phone.state"
    pid = int(wait_for(state, "serving").split()[1])
    process.send_signal(signal.SIGTERM)
    process.communicate(timeout=30)
    assert process.returncode == 0
    assert not (tmp_path / "notified").exists()
    with pytest.raises(ProcessLookupError):
        os.kill(pid, 0)
