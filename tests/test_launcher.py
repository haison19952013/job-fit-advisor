import http.server
import subprocess
import sys
import threading

from scripts import main as launcher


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


def test_frontend_env_hands_the_frontend_its_user_and_key(monkeypatch):
    from pydantic import SecretStr

    from src.config import settings

    monkeypatch.setattr(settings, "user_id", "demo-user")
    monkeypatch.setattr(settings, "user_api_key", SecretStr("k1"))
    assert launcher.frontend_env() == {"USER_ID": "demo-user", "USER_API_KEY": "k1"}
    monkeypatch.setattr(settings, "user_api_key", None)
    assert launcher.frontend_env() == {"USER_ID": "demo-user"}  # no key: warns, sends none
