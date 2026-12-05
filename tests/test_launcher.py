import http.server
import subprocess
import sys
import threading
import time

from src.deployment import launcher


def _serve(status: int):
    class H(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(status)
            self.end_headers()

        def log_message(self, *a):
            pass

    srv = http.server.HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


def test_wait_healthy_true_when_200():
    srv = _serve(200)
    try:
        assert launcher.wait_healthy(f"http://127.0.0.1:{srv.server_port}/", timeout=5)
    finally:
        srv.shutdown()


def test_wait_healthy_false_on_timeout():
    srv = _serve(500)
    try:
        assert not launcher.wait_healthy(f"http://127.0.0.1:{srv.server_port}/", timeout=1.5)
    finally:
        srv.shutdown()


def test_wait_healthy_false_when_process_died():
    dead = subprocess.Popen([sys.executable, "-c", "pass"])
    dead.wait()
    assert not launcher.wait_healthy("http://127.0.0.1:9/", timeout=5, proc=dead)


def test_stop_terminates_children():
    p = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    launcher.stop([p])
    assert p.poll() is not None


def test_spawn_prefixes_stdout_and_stderr(capsys):
    code = "import sys; print('out line'); print('err line', file=sys.stderr)"
    p = launcher.spawn("svc", [sys.executable, "-c", code])
    p.wait()
    for t in threading.enumerate():
        if t is not threading.current_thread() and t.daemon:
            t.join(timeout=2)
    out = capsys.readouterr().out
    assert "[svc] out line" in out
    assert "[svc] err line" in out


def _output_of(code: str, capsys, **kwargs) -> str:
    p = launcher.spawn("svc", [sys.executable, "-c", code], **kwargs)
    p.wait()
    for t in threading.enumerate():
        if t is not threading.current_thread() and t.daemon:
            t.join(timeout=2)
    return capsys.readouterr().out


def test_a_character_the_console_cannot_show_does_not_kill_the_log_thread(monkeypatch):
    import io

    console = io.TextIOWrapper(io.BytesIO(), encoding="cp1252", errors="strict", write_through=True)
    monkeypatch.setattr(sys, "stdout", console)
    code = "import sys; sys.stdout.buffer.write('\\u25b2 Next.js\\nsecond line\\n'.encode('utf-8'))"
    p = launcher.spawn("web", [sys.executable, "-c", code])
    p.wait()
    p.pump.join(timeout=5)
    assert not p.pump.is_alive()
    shown = console.buffer.getvalue().decode("cp1252")
    assert "[web] ? Next.js" in shown and "[web] second line" in shown  # it went on after the first


def test_a_child_can_be_started_without_the_launchers_secrets(monkeypatch, capsys):
    monkeypatch.setenv("OPENROUTER_API_KEY", "model-secret")
    monkeypatch.setenv("SOME_SERVICE_TOKEN", "token-secret")
    monkeypatch.setenv("PLAIN_SETTING", "kept")
    code = (
        "import os; "
        "print([os.environ.get(n) for n in "
        "('OPENROUTER_API_KEY','SOME_SERVICE_TOKEN','PLAIN_SETTING','USER_API_KEY')])"
    )
    handed = {"USER_API_KEY": "the-users-key"}  # what the child is given on purpose is kept
    out = _output_of(code, capsys, extra_env=handed, drop_secrets=True)
    assert "[None, None, 'kept', 'the-users-key']" in out
    assert "model-secret" not in out and "token-secret" not in out


def test_without_the_flag_a_child_inherits_everything_as_before(monkeypatch, capsys):
    monkeypatch.setenv("OPENROUTER_API_KEY", "model-secret")
    out = _output_of("import os; print(os.environ.get('OPENROUTER_API_KEY'))", capsys)
    assert "model-secret" in out


def test_a_child_can_start_in_another_folder(tmp_path, capsys):
    out = _output_of("import os; print(os.getcwd())", capsys, cwd=tmp_path)
    assert tmp_path.name in out


# ---- the Next.js frontend ------------------------------------------------------------------------


def next_settings(**over):
    from pathlib import Path
    from types import SimpleNamespace

    limits = SimpleNamespace(frontend_request_timeout_s=300, max_upload_bytes=5242880)
    base = {
        "backend_url": "http://127.0.0.1:8000",
        "limits": limits,
        "frontend": "streamlit",
        "streamlit_port": 8501,
        "next_port": 8502,
        "web_users_file": Path("no-such-dir") / "web_users.json",  # no file: single-user mode
    }
    return SimpleNamespace(**{**base, **over})


def test_each_frontend_has_its_own_port():
    s = next_settings()
    assert launcher.frontend_port("streamlit", s) == 8501
    assert launcher.frontend_port("next", s) == 8502
    assert launcher.frontend_port("next-dev", s) == 8502


def test_next_runs_through_node_itself_and_listens_on_this_machine_only(monkeypatch):
    monkeypatch.setattr(launcher.shutil, "which", lambda name: "/opt/node")
    start = launcher.next_command("next", 8502)
    assert start[0] == "/opt/node" and start[1] == str(launcher.NEXT_BIN)
    assert start[2:] == ["start", "-H", "127.0.0.1", "-p", "8502"]
    assert launcher.next_command("next-dev", 8502)[2] == "dev"
    assert "npm" not in " ".join(start)  # a `cmd` wrapper would outlive a stopped launcher


def test_next_without_node_says_so(monkeypatch):
    import pytest

    monkeypatch.setattr(launcher.shutil, "which", lambda name: None)
    with pytest.raises(FileNotFoundError, match="node"):
        launcher.next_command("next", 8502)


def test_next_gets_the_backend_the_limits_and_the_key_but_no_user_id(monkeypatch):
    monkeypatch.setattr(launcher, "frontend_env", lambda: {"USER_ID": "demo", "USER_API_KEY": "k1"})
    assert launcher.next_env(next_settings()) == {
        "BACKEND_URL": "http://127.0.0.1:8000",
        "REQUEST_TIMEOUT_S": "300",
        "MAX_UPLOAD_BYTES": "5242880",
        "NEXT_TELEMETRY_DISABLED": "1",
        "USER_API_KEY": "k1",
    }
    monkeypatch.setattr(launcher, "frontend_env", dict)  # no key (it has warned)
    assert "USER_API_KEY" not in launcher.next_env(next_settings())


def test_next_starts_in_its_own_folder_without_the_launchers_secrets(monkeypatch):
    seen = {}
    monkeypatch.setattr(launcher.shutil, "which", lambda name: "/opt/node")
    monkeypatch.setattr(launcher, "frontend_env", lambda: {"USER_API_KEY": "k1"})
    monkeypatch.setattr(launcher, "spawn", lambda name, cmd, **k: seen.update(k, cmd=cmd) or "proc")
    proc, url = launcher.start_frontend("next", next_settings())
    assert (proc, url) == ("proc", "http://localhost:8502")
    assert seen["cwd"] == launcher.WEB_DIR  # so it reads no `.env` of the repository
    assert seen["drop_secrets"] is True and seen["kill_tree"] is True
    assert seen["extra_env"]["USER_API_KEY"] == "k1"


def test_streamlit_still_starts_the_way_it_did(monkeypatch):
    seen = {}
    monkeypatch.setattr(launcher, "frontend_env", lambda: {"USER_API_KEY": "k1"})
    monkeypatch.setattr(launcher, "spawn", lambda name, cmd, **k: seen.update(k, cmd=cmd) or "proc")
    _proc, url = launcher.start_frontend("streamlit", next_settings())
    assert url == "http://localhost:8501"
    assert seen["cmd"][1:4] == ["-m", "streamlit", "run"] and "8501" in seen["cmd"]
    assert set(seen) == {"cmd", "extra_env"}  # no folder change, nothing dropped


def _fake_process(kill_tree: bool):
    from types import SimpleNamespace

    ended = []
    return SimpleNamespace(
        pid=4242,
        kill_tree=kill_tree,
        poll=lambda: None,
        terminate=lambda: ended.append("terminate"),
        wait=lambda timeout=None: 0,
        ended=ended,
    )


def test_stop_ends_the_whole_tree_of_a_frontend_that_asks_for_it_on_windows(monkeypatch):
    from types import SimpleNamespace

    trees = []
    monkeypatch.setattr(launcher, "_end_tree", lambda p: trees.append(p.pid))
    monkeypatch.setattr(launcher, "sys", SimpleNamespace(platform="win32"))
    next_proc, plain = _fake_process(True), _fake_process(False)
    launcher.stop([next_proc, plain])
    assert trees == [4242] and next_proc.ended == []  # the tree, not just the parent
    assert plain.ended == ["terminate"]  # everything else as before


def test_stop_only_terminates_elsewhere(monkeypatch):
    from types import SimpleNamespace

    monkeypatch.setattr(launcher, "_end_tree", lambda p: (_ for _ in ()).throw(AssertionError))
    monkeypatch.setattr(launcher, "sys", SimpleNamespace(platform="linux"))
    proc = _fake_process(True)
    launcher.stop([proc])
    assert proc.ended == ["terminate"]


def test_stop_really_ends_a_grandchild_on_windows(capsys):
    """The case that left node running: a child that started its own child."""
    import pytest

    if sys.platform != "win32":
        pytest.skip("taskkill /T is the Windows way")
    parent_code = (
        "import subprocess, sys, time; "
        "g = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)']); "
        "print('grandchild', g.pid, flush=True); time.sleep(60)"
    )
    p = launcher.spawn("tree", [sys.executable, "-c", parent_code], kill_tree=True)
    deadline = time.monotonic() + 15
    pid = None
    while pid is None and time.monotonic() < deadline:
        time.sleep(0.2)
        for line in capsys.readouterr().out.splitlines():
            if "grandchild" in line:
                pid = int(line.split()[-1])
    assert pid is not None, "the parent never printed its child's pid"

    def alive() -> bool:
        out = subprocess.run(
            ["tasklist", "/FI", f"PID eq {pid}", "/NH"], capture_output=True, text=True, check=False
        ).stdout
        return str(pid) in out

    assert alive()
    launcher.stop([p])
    time.sleep(0.5)
    assert p.poll() is not None
    assert not alive(), "the grandchild survived stop()"


def test_frontend_env_hands_the_frontend_its_user_and_key(monkeypatch):
    from pydantic import SecretStr

    from src.config import settings

    monkeypatch.setattr(settings, "user_id", "demo-user")
    monkeypatch.setattr(settings, "user_api_key", SecretStr("k1"))
    assert launcher.frontend_env() == {"USER_ID": "demo-user", "USER_API_KEY": "k1"}
    monkeypatch.setattr(settings, "user_api_key", None)
    assert launcher.frontend_env() == {"USER_ID": "demo-user"}  # no key: warns, sends none
