import os
import shutil
import signal
import subprocess
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

REPOSITORY = Path(__file__).resolve().parents[2]


@pytest.fixture
def folder():
    path = Path(tempfile.mkdtemp(prefix="viewer-"))
    yield path
    shutil.rmtree(path)


def viewer_env(folder, **overrides):
    """The environment of a test viewer. Port 1: nothing listens there, so it never answers.
    No VIEWER_PHONE_* is inherited (phone-e2e.sh exports them): with them, just health also checks
    a phone listener these tests never start (F2431)."""
    return {
        **{k: v for k, v in os.environ.items() if not k.startswith("VIEWER_PHONE_")},
        "VIEWER_PORT": "1",
        "VIEWER_API_PORT": "1",
        "VIEWER_RUN_DIR": str(folder / "run"),
        **overrides,
    }


def just(*arguments, env, justfile=REPOSITORY / "justfile"):
    # --no-dotenv: a checkout's .env (VIEWER_PHONE_* for one) never reaches the test's recipes.
    return subprocess.run(
        ["just", "--no-dotenv", "--justfile", str(justfile), *arguments],
        cwd=justfile.parent,
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
    )


def healthy_server():
    """Answers 200 on every path of a free port of 127.0.0.1, as a viewer's /api/health does."""

    class Healthy(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.send_header("Content-Length", "0")
            self.end_headers()

        def log_message(self, *_args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Healthy)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def stop(server):
    server.shutdown()
    server.server_close()


def stub_checkout(tmp_path, **scripts):
    """The real justfile in a checkout whose scripts are the given shell bodies."""
    checkout = tmp_path / "checkout"
    (checkout / "scripts").mkdir(parents=True)
    shutil.copy(REPOSITORY / "justfile", checkout / "justfile")
    for name, body in scripts.items():
        script = checkout / "scripts" / f"{name}.sh"
        script.write_text(f"#!/bin/sh\n{body}\n")
        script.chmod(0o755)
    return checkout


def test_the_phone_settings_of_the_environment_and_of_a_dotenv_never_reach_the_tests(
    folder, tmp_path, monkeypatch
):
    """The real justfile in a stub checkout whose .env sets VIEWER_PHONE_*, run the way these tests
    run just health, with VIEWER_PHONE_* exported too: the phone check sees none of them."""
    checkout = stub_checkout(
        tmp_path,
        viewer_pid="echo 1",
        check_phone='echo "phone: ${VIEWER_PHONE_BIND:-unset} ${VIEWER_PHONE_PEER6:-unset}"',
    )
    (checkout / ".env").write_text("VIEWER_PHONE_BIND=100.101.0.1\nVIEWER_PHONE_PEER=100.101.0.2\n")
    monkeypatch.setenv("VIEWER_PHONE_PEER6", "fd7a:115c:a1e0::2")
    server = healthy_server()
    env = viewer_env(folder, VIEWER_PORT=str(server.server_address[1]))
    try:
        result = just("health", env=env, justfile=checkout / "justfile")
        # Without these tests' guards, both would reach it: the case they guard against.
        unguarded = subprocess.run(
            ["just", "--justfile", str(checkout / "justfile"), "health"],
            cwd=checkout,
            # viewer_env drops the caller's VIEWER_PHONE_*, so only the stub .env and this PEER6 count.
            env={**env, "VIEWER_PHONE_PEER6": "fd7a:115c:a1e0::2"},
            capture_output=True,
            text=True,
            timeout=30,
        )
    finally:
        stop(server)
    assert result.returncode == 0, result.stderr
    assert "phone: unset unset" in result.stdout
    assert "phone: 100.101.0.1 fd7a:115c:a1e0::2" in unguarded.stdout


def test_tailscale_serve_checks_the_viewer_not_the_phone_listener(folder, tmp_path):
    """F2441: a phone listener that is not serving fails just health, but never keeps the viewer
    from being served. The real justfile, in a stub checkout whose viewer runs and answers and
    whose phone check fails."""
    checkout = stub_checkout(
        tmp_path, viewer_pid="echo 1", check_phone="echo phone down >&2; exit 1"
    )
    stub = folder / "bin" / "tailscale"
    stub.parent.mkdir()
    stub.write_text(f'#!/bin/sh\necho "$@" >> {folder / "tailscale.args"}\n')
    stub.chmod(0o755)
    server = healthy_server()
    port = server.server_address[1]
    env = viewer_env(
        folder, PATH=f"{stub.parent}:{os.environ['PATH']}", VIEWER_PORT=str(port)
    )
    try:
        health = just("health", env=env, justfile=checkout / "justfile")
        served = just("tailscale-serve", env=env, justfile=checkout / "justfile")
    finally:
        stop(server)
    assert health.returncode != 0
    assert "phone down" in health.stderr
    assert served.returncode == 0, served.stderr
    assert (folder / "tailscale.args").read_text() == f"serve --bg --http=80 {port}\n"


def run_viewer(env):
    return subprocess.run(
        [str(REPOSITORY / "scripts" / "run_viewer.sh")],
        cwd=REPOSITORY,
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
    )


def instance(folder, name):
    """A viewer instance's private run folder, as run_viewer.sh makes it."""
    path = folder / name
    path.mkdir(mode=0o700)
    return viewer_env(folder, VIEWER_RUN_DIR=str(path))


def lookalike(folder):
    """A process whose command line is 'bash .../scripts/run_viewer.sh', like a worker's viewer."""
    script = folder / "scripts" / "run_viewer.sh"
    script.parent.mkdir(exist_ok=True)
    script.write_text("sleep 60\n")
    return subprocess.Popen(["bash", str(script)], start_new_session=True)


def end(*processes):
    for process in processes:
        if process.poll() is None:
            os.killpg(process.pid, signal.SIGKILL)
        process.wait()


def require_ps():
    try:
        probe = subprocess.run(
            ["ps", "-o", "command=", "-p", str(os.getpid())],
            capture_output=True,
            text=True,
        )
    except PermissionError as error:
        pytest.skip(f"ps cannot list processes here: {error}")
    if probe.returncode != 0:
        pytest.skip(f"ps cannot list processes here: {probe.stderr.strip()}")


def write_pid(env, pid):
    (Path(env["VIEWER_RUN_DIR"]) / "viewer.pid").write_text(f"{pid}\n")


def test_run_viewer_refuses_a_run_folder_that_is_not_private(folder):
    """viewer.pid and phone.state are trusted only because no one else can write their folder."""
    shared = folder / "shared"
    shared.mkdir(mode=0o755)
    shared.chmod(0o755)
    result = run_viewer(viewer_env(folder, VIEWER_RUN_DIR=str(shared)))
    assert result.returncode == 1
    assert "must be yours with mode 0700" in result.stderr
    assert list(shared.iterdir()) == []


def test_run_viewer_makes_its_run_folder_private_and_removes_its_pid_file_on_exit(folder):
    """A stub uv exits at once, as a backend that fails to start; the run still cleans up."""
    stub = folder / "bin" / "uv"
    stub.parent.mkdir()
    stub.write_text("#!/bin/sh\nexit 1\n")
    stub.chmod(0o755)
    run = folder / "run"
    env = viewer_env(
        folder, PATH=f"{stub.parent}:{os.environ['PATH']}", VIEWER_PHONE_BIND=""
    )
    run_viewer(env)
    assert run.stat().st_mode & 0o777 == 0o700
    assert list(run.iterdir()) == []


def test_run_viewer_refuses_to_start_beside_the_viewer_of_its_run_folder(folder):
    """A second run would overwrite the first's PID file, then remove it on exit."""
    require_ps()
    env = instance(folder, "mine")
    viewer = lookalike(folder)
    write_pid(env, viewer.pid)
    try:
        result = run_viewer(env)
    finally:
        end(viewer)
    assert result.returncode == 1
    assert f"(run_viewer.sh, PID {viewer.pid}) already runs" in result.stderr
    assert (Path(env["VIEWER_RUN_DIR"]) / "viewer.pid").read_text() == f"{viewer.pid}\n"


def test_down_ignores_a_viewer_that_is_not_this_instance(folder):
    """The live viewer, a worker's test viewer or a decoy: just down never stops another instance's."""
    env = instance(folder, "mine")
    other = lookalike(folder)
    try:
        result = just("down", env=env)
        assert result.returncode == 0, result.stderr
        assert "The viewer isn't running" in result.stdout
        assert other.poll() is None
    finally:
        end(other)


def test_down_stops_only_this_instance(folder):
    require_ps()
    first, second = instance(folder, "first"), instance(folder, "second")
    first_viewer, second_viewer = lookalike(folder), lookalike(folder)
    write_pid(first, first_viewer.pid)
    write_pid(second, second_viewer.pid)
    # Reaped as soon as it exits, as launchd reaps the viewer just up started under nohup.
    reaper = threading.Thread(target=first_viewer.wait, daemon=True)
    reaper.start()
    try:
        result = just("down", env=first)
        assert result.returncode == 0, result.stdout + result.stderr
        assert "The viewer is stopped" in result.stdout
        reaper.join(timeout=5)
        assert first_viewer.returncode is not None
        assert second_viewer.poll() is None
    finally:
        end(first_viewer, second_viewer)


def test_down_counts_an_unreaped_viewer_as_stopped(folder):
    """An exited process stays a zombie until its parent reaps it, and kill -0 still succeeds on it."""
    require_ps()
    env = instance(folder, "mine")
    viewer = lookalike(folder)
    write_pid(env, viewer.pid)
    try:
        # Nothing reaps the viewer while just down runs.
        result = just("down", env=env)
    finally:
        end(viewer)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "The viewer is stopped" in result.stdout


def test_down_does_not_signal_a_reused_pid(folder):
    """A crash or reboot leaves the PID file; its PID may now be another program's."""
    require_ps()
    env = instance(folder, "mine")
    other = subprocess.Popen(["sleep", "60"], start_new_session=True)
    write_pid(env, other.pid)
    try:
        result = just("down", env=env)
        assert "The viewer isn't running" in result.stdout
        assert other.poll() is None
    finally:
        end(other)


def test_up_does_not_call_a_silent_viewer_already_running(folder):
    """This instance's run_viewer.sh runs but does not answer: just up says so and exits 1."""
    require_ps()
    env = instance(folder, "mine")
    viewer = lookalike(folder)
    write_pid(env, viewer.pid)
    try:
        # --no-deps: setup would write .env and config/ into the repository.
        result = just("--no-deps", "up", env=env)
    finally:
        end(viewer)
    assert result.returncode == 1, result.stdout + result.stderr
    assert "already running" not in result.stdout
    assert f"(PID {viewer.pid}) runs but isn't answering" in result.stderr


def test_health_fails_when_this_instance_is_not_running_even_if_its_port_answers(folder):
    """Another viewer on the same port (the live one, in a clone left on its defaults) is not this one."""
    server = healthy_server()
    env = instance(folder, "mine")
    try:
        result = just("health", env={**env, "VIEWER_PORT": str(server.server_address[1])})
    finally:
        stop(server)
    assert result.returncode != 0
    assert "This viewer isn't running" in result.stderr


def stub_viewer(folder):
    """The real run_viewer.sh, run_phone.sh and viewer_pid.sh in a checkout whose uv, vite and
    osascript are stubs: the backend writes its PID to api.pid, the listener says `serving`, and
    each notification adds a line to osascript.calls. Returns the running run_viewer.sh."""
    checkout = folder / "checkout"
    (checkout / "scripts").mkdir(parents=True)
    for name in ("run_viewer.sh", "run_phone.sh", "viewer_pid.sh"):
        shutil.copy(REPOSITORY / "scripts" / name, checkout / "scripts" / name)
    bin_folder = folder / "bin"
    vite = checkout / "frontend" / "node_modules" / ".bin" / "vite"
    vite.parent.mkdir(parents=True)
    bin_folder.mkdir()
    stubs = {
        vite: "exec sleep 60",
        bin_folder / "uv": (
            'case "$*" in *session_viewer_backend.phone*)\n'
            '    echo "serving $$" > "$VIEWER_PHONE_STATE"; exec sleep 60;;\n'
            "esac\n"
            f'echo $$ > {folder / "api.pid"}; exec sleep 60'
        ),
        bin_folder / "osascript": f"echo shown >> {folder / 'osascript.calls'}",
    }
    for path, body in stubs.items():
        path.write_text(f"#!/bin/sh\n{body}\n")
        path.chmod(0o755)
    run = folder / "run"
    env = viewer_env(
        folder,
        PATH=f"{bin_folder}:{os.environ['PATH']}",
        VIEWER_PHONE_BIND="100.101.0.1",
        VIEWER_PHONE_BIND6="fd7a:115c:a1e0::1",
        VIEWER_PHONE_PEER="100.101.0.2",
        VIEWER_PHONE_PEER6="fd7a:115c:a1e0::2",
        VIEWER_PHONE_STATE=str(run / "phone.state"),
    )
    viewer = subprocess.Popen(
        [str(checkout / "scripts" / "run_viewer.sh")],
        cwd=checkout,
        env=env,
        stderr=subprocess.PIPE,
        text=True,
        start_new_session=True,
    )
    for _ in range(100):
        state = run / "phone.state"
        if (folder / "api.pid").exists() and state.exists() and state.read_text().startswith("serving"):
            return viewer
        threading.Event().wait(0.1)
    end(viewer)
    pytest.fail("the stub viewer did not start")


def notifications(folder):
    calls = folder / "osascript.calls"
    return len(calls.read_text().splitlines()) if calls.exists() else 0


def test_a_server_that_exits_on_its_own_takes_the_listener_and_tells_the_owner(folder):
    """F2522: every exit that leaves the listener not serving notifies the owner, this one too."""
    viewer = stub_viewer(folder)
    try:
        os.kill(int((folder / "api.pid").read_text()), signal.SIGKILL)
        _, stderr = viewer.communicate(timeout=15)
    finally:
        end(viewer)
    assert notifications(folder) == 1
    assert (folder / "run" / "phone.state").read_text() == "not serving: the viewer stopped\n"
    assert "the phone listener with it" in stderr
    assert not (folder / "run" / "viewer.pid").exists()


def test_a_stop_asked_with_term_tells_no_one(folder):
    """just down sends TERM: a stop the owner asked for needs no notification."""
    viewer = stub_viewer(folder)
    try:
        viewer.terminate()
        viewer.communicate(timeout=15)
    finally:
        end(viewer)
    assert notifications(folder) == 0
    assert not (folder / "run" / "viewer.pid").exists()


def test_run_viewer_refuses_to_start_while_another_run_holds_the_start_lock(folder):
    """F2521: of two runs at once, the second may not check and write the PID file meanwhile."""
    env = instance(folder, "mine")
    (Path(env["VIEWER_RUN_DIR"]) / "start.lock").mkdir()
    result = run_viewer(env)
    assert result.returncode == 1
    assert "Another viewer is starting" in result.stderr
    assert sorted(p.name for p in Path(env["VIEWER_RUN_DIR"]).iterdir()) == ["start.lock"]


def test_run_viewer_leaves_a_pid_file_that_no_longer_holds_its_pid(folder):
    """F2521: a run whose file another run has since taken must not delete the other's on exit."""
    viewer = stub_viewer(folder)
    pid_file = folder / "run" / "viewer.pid"
    assert pid_file.read_text() == f"{viewer.pid}\n"
    assert not (folder / "run" / "start.lock").exists()
    try:
        pid_file.write_text("4242\n")
        os.kill(int((folder / "api.pid").read_text()), signal.SIGKILL)
        viewer.communicate(timeout=15)
    finally:
        end(viewer)
    assert pid_file.read_text() == "4242\n"


def test_an_empty_run_folder_setting_counts_as_unset(folder):
    """M4: absolute_path("") is the checkout itself, which must never become the run folder."""
    env = {k: v for k, v in viewer_env(folder).items() if k != "VIEWER_RUN_DIR"}
    unset = just("--evaluate", "VIEWER_RUN_DIR", env=env)
    empty = just("--evaluate", "VIEWER_RUN_DIR", env={**env, "VIEWER_RUN_DIR": ""})
    assert unset.stdout == empty.stdout == str(Path(env["HOME"]) / ".hive" / "viewer")


def test_down_names_what_a_stuck_viewer_started(folder):
    """M5: kill -9 of run_viewer.sh alone would orphan its servers and the phone listener."""
    require_ps()
    env = instance(folder, "mine")
    script = folder / "scripts" / "run_viewer.sh"
    script.parent.mkdir()
    script.write_text(f"trap '' TERM\nsleep 60 &\necho $! > {folder / 'child.pid'}\nwait\n")
    viewer = subprocess.Popen(["bash", str(script)], start_new_session=True)
    write_pid(env, viewer.pid)
    try:
        for _ in range(50):
            if (folder / "child.pid").exists():
                break
            threading.Event().wait(0.1)
        result = just("down", env=env)
        child = (folder / "child.pid").read_text().strip()
    finally:
        end(viewer)
    assert result.returncode == 1
    assert f"kill -9 {viewer.pid} {child}" in result.stderr
