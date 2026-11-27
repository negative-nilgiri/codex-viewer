"""scripts/check_phone.sh (just health's phone check) and scripts/run_phone.sh (its supervisor).

Loopback stands in for the tailnet: check_phone.sh compares lsof's text with the configured
addresses, whatever they are. osascript and, where said, uv are faked."""

import os
import signal
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest
from test_phone_server import free_port

REPOSITORY = Path(__file__).resolve().parents[2]
NOTIFICATION = 'display notification "The phone listener is not serving: run just health" with title "Sessions viewer"'


def environment(tmp_path, port, **extra):
    tmp_path.chmod(0o700)
    return {
        **os.environ,
        "VIEWER_PHONE_BIND": "127.0.0.1",
        "VIEWER_PHONE_BIND6": "::1",
        "VIEWER_PHONE_PEER": "100.101.0.2",
        "VIEWER_PHONE_PEER6": "fd7a:115c:a1e0::2",
        "VIEWER_PHONE_PORT": str(port),
        "VIEWER_PHONE_STATE": str(tmp_path / "phone.state"),
        **extra,
    }


def holder(
    port,
    addresses=("127.0.0.1", "::1"),
    options=(),
    name="session_viewer_backend.phone",
):
    """A process listening on these addresses at port, its command line holding name: the
    listener's module by default, as check_phone.sh looks for."""
    code = (
        "import socket, sys, time\n"
        "held = []\n"
        f"for address in {list(addresses)!r}:\n"
        "    s = socket.socket(socket.AF_INET6 if ':' in address else socket.AF_INET)\n"
        f"    for option in {list(options)!r}:\n"
        "        s.setsockopt(socket.SOL_SOCKET, option, 1)\n"
        f"    s.bind((address, {port}))\n"
        "    s.listen()\n"
        "    held.append(s)\n"
        "print('ready', flush=True)\n"
        "time.sleep(60)\n"
    )
    process = subprocess.Popen(
        [sys.executable, "-c", code, name], stdout=subprocess.PIPE, text=True
    )
    assert process.stdout.readline() == "ready\n"
    return process


def check(tmp_path, port, *arguments, **extra):
    return subprocess.run(
        [str(REPOSITORY / "scripts" / "check_phone.sh"), *arguments],
        env=environment(tmp_path, port, **extra),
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
    unset = {
        name: ""
        for name in (
            "VIEWER_PHONE_BIND",
            "VIEWER_PHONE_BIND6",
            "VIEWER_PHONE_PEER",
            "VIEWER_PHONE_PEER6",
        )
    }
    done = check(tmp_path, 1, **unset)
    assert (done.returncode, done.stdout, done.stderr) == (0, "", "")


def test_a_partial_configuration_is_named_but_passes(tmp_path):
    """1 to 3 of the 4 set: no listener starts, and health says which are missing, names only."""
    done = check(tmp_path, 1, VIEWER_PHONE_BIND6="", VIEWER_PHONE_PEER6="")
    assert done.returncode == 0
    assert done.stdout == (
        "The phone listener is not configured, so it does not run: "
        "VIEWER_PHONE_BIND6 VIEWER_PHONE_PEER6 not set.\n"
    )
    assert "127.0.0.1" not in done.stdout and "100.101.0.2" not in done.stdout


def test_the_listener_alone_on_both_addresses_passes(tmp_path, stop):
    needs_ps()
    port = free_port()
    listener = holder(port)
    stop(listener)
    (tmp_path / "phone.state").write_text(f"serving {listener.pid}\n")
    done = check(tmp_path, port)
    assert done.returncode == 0, done.stderr


def test_a_stale_state_file_fails_even_with_another_process_on_the_port(tmp_path, stop):
    """N1: the listener killed with SIGKILL leaves `serving`; a squatter then holds its port."""
    port = free_port()
    listener = holder(port)
    (tmp_path / "phone.state").write_text(f"serving {listener.pid}\n")
    listener.send_signal(signal.SIGKILL)
    listener.wait()
    squatter = holder(port)
    stop(squatter)
    done = check(tmp_path, port)
    assert done.returncode == 1
    assert f"its process {listener.pid} is gone" in done.stderr
    assert "Another program may hold port" in done.stderr
    assert str(squatter.pid) in done.stderr


def test_the_pid_of_a_squatter_in_the_state_file_fails_when_it_holds_other_addresses(
    tmp_path, stop
):
    port = free_port()
    squatter = holder(port, ("127.0.0.1",))
    stop(squatter)
    (tmp_path / "phone.state").write_text(f"serving {squatter.pid}\n")
    done = check(tmp_path, port)
    assert done.returncode == 1
    assert "is not alone listening" in done.stderr


def test_another_listener_on_the_port_fails(tmp_path, stop):
    port = free_port()
    listener = holder(port)
    stop(listener)
    # A wildcard bind beside the listener's exact ones gets only loopback traffic, but holds the port.
    squatter = holder(port, ("0.0.0.0",), (socket.SO_REUSEADDR,))
    stop(squatter)
    (tmp_path / "phone.state").write_text(f"serving {listener.pid}\n")
    done = check(tmp_path, port)
    assert done.returncode == 1
    assert "is not alone listening" in done.stderr
    assert str(squatter.pid) in done.stderr


def test_a_pid_that_is_not_the_listener_fails_even_alone_on_both_addresses(
    tmp_path, stop
):
    """The PID of a crashed listener, reused by another program that took its port."""
    needs_ps()
    port = free_port()
    other = holder(port, name="something-else")
    stop(other)
    (tmp_path / "phone.state").write_text(f"serving {other.pid}\n")
    done = check(tmp_path, port)
    assert done.returncode == 1
    assert f"process {other.pid} is not the phone listener" in done.stderr


def test_a_state_file_in_a_folder_others_can_write_is_not_trusted(tmp_path, stop):
    port = free_port()
    listener = holder(port)
    stop(listener)
    shared = tmp_path / "shared"
    shared.mkdir()
    shared.chmod(0o755)
    (shared / "phone.state").write_text(f"serving {listener.pid}\n")
    done = check(tmp_path, port, VIEWER_PHONE_STATE=str(shared / "phone.state"))
    assert done.returncode == 1
    assert "is not yours with mode 0700" in done.stderr


@pytest.mark.parametrize(
    "state", ["not serving: the port is held\n", "", "starting\n", "serving x\n"]
)
def test_a_state_other_than_serving_fails_with_it(tmp_path, state):
    (tmp_path / "phone.state").write_text(state)
    done = check(tmp_path, free_port())
    assert done.returncode == 1
    assert "The phone listener is not serving" in done.stderr
    if state.startswith("not serving"):
        assert "says 'not serving: the port is held'" in done.stderr


def test_wait_waits_while_the_listener_starts(tmp_path, stop):
    needs_ps()
    port = free_port()
    listener = holder(port)
    stop(listener)
    state = tmp_path / "phone.state"
    state.write_text("starting\n")
    threading.Timer(1.0, lambda: state.write_text(f"serving {listener.pid}\n")).start()
    assert check(tmp_path, port).returncode == 1
    done = check(tmp_path, port, "wait")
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
        env=environment(tmp_path, free_port(), PATH=path),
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
    """The real listener, through uv: a loopback bind address is refused at once."""
    path = fake_programs(tmp_path)
    process = run_phone(tmp_path, path)
    _, stderr = process.communicate(timeout=120)
    assert process.returncode == 2
    state = (tmp_path / "phone.state").read_text()
    assert state.startswith(
        "not serving: VIEWER_PHONE_BIND is outside Tailscale's 100.64.0.0/10 range."
    )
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
