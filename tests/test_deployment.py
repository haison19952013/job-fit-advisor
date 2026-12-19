"""Preflight (src/deployment): the checks, the backend's /readyz, the smoke test and the launcher's
refusal to start. No Docker and no model: services and the model client are replaced by fakes."""
# ruff: noqa: F811  (fixtures are imported and used as arguments)

import http.server
import json
import socket
import threading
from pathlib import Path
from types import SimpleNamespace
from typing import ClassVar

from pydantic import SecretStr

from src.backend.harness.policy import CANDIDATE_SCOPES
from src.backend.harness.users import add_user
from src.backend.services import vector_memory
from src.backend.services.vector_memory import HashEmbedder, MemoryNotes
from src.config import settings
from src.deployment import checks, launcher, preflight, smoke
from tests.test_e2e_harness import client  # noqa: F401  (fixture)


def fake_settings(tmp_path: Path, **over) -> SimpleNamespace:
    key = add_user(tmp_path / "users.json", "demo", sorted(CANDIDATE_SCOPES), rotate=True)
    base = {
        "user_id": "demo",
        "user_api_key": SecretStr(key),
        "users_file": tmp_path / "users.json",
        "web_users_file": tmp_path / "web_users.json",
        "roles_by_provider": lambda: {"openrouter": ["advisor", "scoring"]},
        "models_in_use": lambda: ["advisor", "scoring"],
        "model_name": lambda role: "openrouter/x",
        "provider_key": lambda provider: SecretStr("k"),
        "key_env_name": lambda provider: "OPENROUTER_API_KEY",
        "ollama_base_url": "http://localhost:11434/",
        "qdrant_url": "http://localhost:6333",
        "otlp_endpoint": "http://localhost:4318",
        "smtp_host": "localhost",
        "smtp_port": 1025,
    }
    return SimpleNamespace(**{**base, **over})


# ---- static checks -------------------------------------------------------------------------------


def test_user_and_scopes_pass_for_a_full_user(tmp_path):
    assert checks.user_in_env(fake_settings(tmp_path)).ok
    assert checks.user_record(fake_settings(tmp_path)).ok


def test_missing_user_variables_are_named(tmp_path):
    result = checks.user_in_env(fake_settings(tmp_path, user_id=None, user_api_key=None))
    assert not result.ok and result.required
    assert "USER_ID" in result.detail and "USER_API_KEY" in result.detail


def test_a_key_that_matches_no_user_fails(tmp_path):
    result = checks.user_record(fake_settings(tmp_path, user_api_key=SecretStr("stale")))
    assert not result.ok and "matches no user" in result.detail


def test_a_key_of_another_user_fails(tmp_path):
    s = fake_settings(tmp_path)
    other = add_user(s.users_file, "other", sorted(CANDIDATE_SCOPES))
    result = checks.user_record(fake_settings(tmp_path, user_api_key=SecretStr(other)))
    assert not result.ok and "not to USER_ID" in result.detail


def test_a_user_without_the_memory_scope_fails_and_says_which(tmp_path):
    s = fake_settings(tmp_path)
    old_key = add_user(s.users_file, "old", sorted(CANDIDATE_SCOPES - {"memory:note"}))
    result = checks.user_record(
        fake_settings(tmp_path, user_id="old", user_api_key=SecretStr(old_key))
    )
    assert not result.ok and "memory:note" in result.detail


def test_model_key_check_names_the_variable(tmp_path):
    bad = checks.provider_key(fake_settings(tmp_path, provider_key=lambda provider: None))
    assert not bad.ok and "OPENROUTER_API_KEY" in bad.detail
    assert checks.provider_key(fake_settings(tmp_path)).ok


def test_port_check_sees_a_busy_port():
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        assert not checks.port_free(listener.getsockname()[1]).ok
    free = socket.socket()
    free.bind(("127.0.0.1", 0))
    port = free.getsockname()[1]
    free.close()
    assert checks.port_free(port).ok


def test_qdrant_is_required_only_when_configured(tmp_path, monkeypatch):
    monkeypatch.setattr(checks, "http_ok", lambda url: False)
    down = checks.qdrant(fake_settings(tmp_path))
    assert not down.ok and down.required
    off = checks.qdrant(fake_settings(tmp_path, qdrant_url=""))
    assert off.ok and "off" in off.detail
    monkeypatch.setattr(checks, "http_ok", lambda url: True)
    assert checks.qdrant(fake_settings(tmp_path)).ok


def test_observability_services_only_warn(tmp_path, monkeypatch):
    monkeypatch.setattr(checks, "http_ok", lambda url: False)
    monkeypatch.setattr(checks, "tcp_open", lambda host, port: False)
    s = fake_settings(tmp_path)
    for result in (checks.tempo(s), checks.prometheus(), checks.grafana(), checks.mailpit(s)):
        assert not result.ok and not result.required
    assert checks.tempo(fake_settings(tmp_path, otlp_endpoint="")).ok


def test_table_marks_fail_warn_and_gives_the_hint(tmp_path):
    rows = [
        checks.okay("a", True, "fine"),
        checks.fail("b", True, "broken", "do this"),
        checks.fail("c", False, "slow", "optional"),
    ]
    text = checks.table(rows)
    assert "[ok  ] a" in text and "[FAIL] b" in text and "[warn] c" in text and "-> do this" in text
    assert checks.failed(rows, required=True) == [rows[1]]
    assert checks.failed(rows, required=False) == [rows[2]]


# ---- the backend's /readyz ---------------------------------------------------------------------


def test_readyz_is_public_and_ready_when_nothing_is_missing(client, monkeypatch):
    monkeypatch.setattr(settings, "qdrant_url", "")
    r = client.get("/readyz")  # no API key
    assert r.status_code == 200 and r.json()["ready"] is True
    names = {c["name"] for c in r.json()["checks"]}
    assert {"agents", "app database", "session database", "long-term memory"} <= names


def test_readyz_says_503_while_memory_is_still_loading(client, monkeypatch):
    monkeypatch.setattr(settings, "qdrant_url", "http://localhost:6333")
    monkeypatch.setattr(vector_memory.notes, "store", None)
    monkeypatch.setattr(vector_memory.notes, "error", None)
    r = client.get("/readyz")
    assert r.status_code == 503 and r.json()["ready"] is False
    memory = next(c for c in r.json()["checks"] if c["name"] == "long-term memory")
    assert not memory["ok"] and "embedding model" in memory["detail"]


def test_readyz_is_ready_once_the_store_exists(client, monkeypatch):
    monkeypatch.setattr(settings, "qdrant_url", "http://localhost:6333")
    monkeypatch.setattr(vector_memory.notes, "store", MemoryNotes(HashEmbedder()))
    assert client.get("/readyz").status_code == 200


def test_readyz_reports_an_unwritable_database(client, monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "qdrant_url", "")
    monkeypatch.setattr(settings, "app_db", str(tmp_path / "no-such-dir" / "app.db"))
    r = client.get("/readyz")
    assert r.status_code == 503
    assert not next(c for c in r.json()["checks"] if c["name"] == "app database")["ok"]


def serve_readyz(status: int, body: dict):
    class H(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(status)
            self.end_headers()
            self.wfile.write(json.dumps(body).encode())

        def log_message(self, *a):
            pass

    srv = http.server.HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


def test_readiness_turns_the_report_into_checks_and_memory_only_warns():
    body = {
        "ready": False,
        "checks": [
            {"name": "app database", "ok": True, "detail": "writable"},
            {"name": "long-term memory", "ok": False, "detail": "not ready: loading"},
        ],
    }
    srv = serve_readyz(503, body)
    try:
        got = checks.readiness(f"http://127.0.0.1:{srv.server_port}")
    finally:
        srv.shutdown()
    assert [c.ok for c in got] == [True, False]
    assert got[1].required is False and got[0].required is True


def test_readiness_when_the_backend_does_not_answer():
    only = checks.readiness("http://127.0.0.1:9")
    assert len(only) == 1 and only[0].name == "backend ready" and not only[0].ok


def test_wait_ready_polls_until_everything_is_ready(monkeypatch):
    reports = [[checks.fail("m", False, "loading", "")], [checks.okay("m", False, "ready")]]
    monkeypatch.setattr(checks, "readiness", lambda url: reports.pop(0))
    assert not checks.failed(preflight.wait_ready("x", timeout=5, pause=0))


def test_wait_ready_gives_up_at_the_deadline_or_when_the_backend_died(monkeypatch):
    monkeypatch.setattr(checks, "readiness", lambda url: [checks.fail("m", False, "loading", "")])
    assert checks.failed(preflight.wait_ready("x", timeout=0, pause=0))
    assert checks.failed(preflight.wait_ready("x", timeout=99, alive=lambda: False, pause=0))


# ---- the smoke test ------------------------------------------------------------------------------


def test_memory_round_trip_leaves_nothing_behind(tmp_path, monkeypatch):
    store = MemoryNotes(HashEmbedder())
    monkeypatch.setattr(vector_memory.notes, "warm", lambda: None)
    monkeypatch.setattr(vector_memory.notes, "store", store)
    result = smoke.memory_round_trip(fake_settings(tmp_path))
    assert result.ok, result.detail
    assert store.list(smoke.THROWAWAY_USER) == []


def test_memory_round_trip_is_skipped_when_memory_is_off(tmp_path):
    assert smoke.memory_round_trip(fake_settings(tmp_path, qdrant_url="")).ok


def test_memory_round_trip_reports_a_broken_store(tmp_path, monkeypatch):
    monkeypatch.setattr(vector_memory.notes, "warm", lambda: None)
    monkeypatch.setattr(vector_memory.notes, "store", None)  # warm did not build one
    result = smoke.memory_round_trip(fake_settings(tmp_path))
    assert not result.ok and result.required


class FakeClient:
    text = "OK"
    calls: ClassVar[list] = [
        {"kind": "tool_call", "tool": "list_my_files", "decision": "allow", "code": None}
    ]

    def __init__(self, *a, **k):
        pass

    def new_chat(self):
        return "c" * 32

    def chat_turn(self, chat, text):
        return {"text": self.text}

    def chat_log(self, chat):
        return {"timeline": self.calls}


def run_smoke(tmp_path, monkeypatch, **attrs):
    monkeypatch.setattr(smoke, "BackendClient", type("C", (FakeClient,), attrs))
    return smoke.chat_and_tool(fake_settings(tmp_path), "http://x")


def test_chat_and_tool_pass(tmp_path, monkeypatch):
    assert all(c.ok for c in run_smoke(tmp_path, monkeypatch))


def test_a_silent_model_fails_the_chat_check(tmp_path, monkeypatch):
    got = run_smoke(tmp_path, monkeypatch, text="  ")
    assert len(got) == 1 and not got[0].ok and got[0].required


def test_a_denied_tool_call_is_a_required_failure(tmp_path, monkeypatch):
    denied = [{"kind": "tool_call", "tool": "list_my_files", "decision": "deny", "code": "x"}]
    tool = run_smoke(tmp_path, monkeypatch, calls=denied)[-1]
    assert not tool.ok and tool.required and "denied" in tool.detail


def test_a_model_that_skips_the_tool_only_warns(tmp_path, monkeypatch):
    tool = run_smoke(tmp_path, monkeypatch, calls=[])[-1]
    assert not tool.ok and not tool.required


# ---- the launcher --------------------------------------------------------------------------------


LAUNCH_SETTINGS = SimpleNamespace(frontend="streamlit", streamlit_port=8501, next_port=8502)


def test_the_launcher_does_not_start_anything_when_a_required_check_fails(monkeypatch):
    bad = [checks.fail("user in .env", True, "missing USER_ID", "add it")]
    monkeypatch.setattr(preflight, "load_settings", lambda: (LAUNCH_SETTINGS, None))
    monkeypatch.setattr(
        checks, "static_checks", lambda s, ports=(), frontend=None, tunnel=False: bad
    )

    def no_spawn(*a, **k):
        raise AssertionError("must not start a process")

    monkeypatch.setattr(launcher, "spawn", no_spawn)
    assert launcher.main([]) == 1
    assert launcher.main(["--frontend", "next"]) == 1


def test_the_launcher_asks_for_the_ports_it_will_use(monkeypatch):
    seen = {}
    monkeypatch.setattr(preflight, "load_settings", lambda: (LAUNCH_SETTINGS, None))
    monkeypatch.setattr(
        checks,
        "static_checks",
        lambda s, ports=(), frontend=None, tunnel=False: (
            seen.update(ports=ports, frontend=frontend) or []
        ),
    )
    assert launcher.preflight_before_start()
    assert seen == {"ports": (launcher.BACKEND_PORT, 8501), "frontend": "streamlit"}
    # the flag wins over the setting, and the port is the chosen frontend's
    assert launcher.preflight_before_start("next")
    assert seen == {"ports": (launcher.BACKEND_PORT, 8502), "frontend": "next"}


# ---- the Next.js frontend's checks ---------------------------------------------------------------

NEXT_CHECKS = ("Node.js (Next.js frontend)", "Next.js frontend installed", "Next.js frontend built")


def fake_node(monkeypatch, stdout: str | None):
    """A Node that answers `--version` with `stdout`; None means there is no node on the PATH."""
    monkeypatch.setattr(checks, "_which", lambda name: None if stdout is None else "/usr/bin/node")
    monkeypatch.setattr(checks, "_run_for_output", lambda cmd: stdout or "")


def test_node_must_be_new_enough_and_the_hint_says_what_to_do(monkeypatch):
    fake_node(monkeypatch, "v24.13.0\n")
    assert checks.node_installed(required=True).ok
    fake_node(monkeypatch, "v22.1.0\n")
    old = checks.node_installed(required=True)
    assert not old.ok and "needs 24" in old.detail and "install Node" in old.hint
    fake_node(monkeypatch, None)
    assert "not found" in checks.node_installed(required=True).detail
    fake_node(monkeypatch, "not a version")
    assert not checks.node_installed(required=True).ok  # an answer we cannot read is not a pass


def test_the_build_check_looks_for_the_build_id_and_names_the_commands(tmp_path, monkeypatch):
    monkeypatch.setattr(checks, "FRONTEND_JS_DIR", tmp_path)
    missing = checks.frontend_built(required=True)
    assert not missing.ok and "npm run build" in missing.hint and "src/frontend-js" in missing.hint
    (tmp_path / ".next").mkdir()
    (tmp_path / ".next" / "BUILD_ID").write_text("x")
    assert checks.frontend_built(required=True).ok


def test_the_dependency_check_looks_for_the_next_binary(tmp_path, monkeypatch):
    monkeypatch.setattr(checks, "FRONTEND_JS_DIR", tmp_path)
    assert not checks.frontend_dependencies(required=False).ok
    binary = tmp_path / "node_modules" / "next" / "dist" / "bin"
    binary.mkdir(parents=True)
    (binary / "next").write_text("")
    assert checks.frontend_dependencies(required=False).ok


def test_the_next_checks_are_required_only_for_the_frontend_that_starts(tmp_path, monkeypatch):
    monkeypatch.setattr(checks, "http_ok", lambda url: False)
    monkeypatch.setattr(checks, "tcp_open", lambda host, port: False)
    fake_node(monkeypatch, None)  # nothing is installed: every Next.js check fails
    monkeypatch.setattr(checks, "FRONTEND_JS_DIR", tmp_path / "empty")  # (here they really exist)
    s = fake_settings(
        tmp_path, frontend="streamlit", app_db=str(tmp_path / "app.db"), search_api_key=None
    )

    def required(kind):
        got = {c.name: c for c in checks.static_checks(s, frontend=kind)}
        assert all(not got[name].ok for name in NEXT_CHECKS)
        return {name: got[name].required for name in NEXT_CHECKS}

    off = dict.fromkeys(NEXT_CHECKS, False)
    assert required("streamlit") == off  # the setting's own frontend; Next only warns
    assert required(None) == off  # no flag: the setting
    assert required("next") == dict.fromkeys(NEXT_CHECKS, True)
    # `next dev` compiles on demand, so it needs node and the packages but no build
    assert required("next-dev") == {
        NEXT_CHECKS[0]: True,
        NEXT_CHECKS[1]: True,
        NEXT_CHECKS[2]: False,
    }


def test_a_settings_error_is_reported_not_raised(monkeypatch):
    problem = checks.fail("settings", True, "Missing settings: x", "fix")
    monkeypatch.setattr(preflight, "load_settings", lambda: (None, problem))
    assert not launcher.preflight_before_start()


def test_preflight_main_fails_with_exit_code_1(monkeypatch, capsys):
    monkeypatch.setattr(preflight, "load_settings", lambda: (SimpleNamespace(), None))
    bad = [checks.fail("model key", True, "not set", "put it in .env")]
    monkeypatch.setattr(checks, "static_checks", lambda s, ports=(): bad)
    monkeypatch.setattr(
        checks, "readiness", lambda url: [checks.fail("backend ready", True, "", "")]
    )
    assert preflight.main([]) == 1
    assert "NOT READY" in capsys.readouterr().out


def test_ollama_preflight_checks_the_server_not_a_key(tmp_path, monkeypatch):
    s = fake_settings(
        tmp_path,
        roles_by_provider=lambda: {"ollama": ["advisor"]},
        models_in_use=lambda: ["advisor"],
        model_name=lambda role: "gemma4:12b",
    )
    monkeypatch.setattr(checks, "http_ok", lambda url: url == "http://localhost:11434/api/tags")
    ok = checks.provider_key(s)
    assert ok.ok and "advisor: gemma4:12b" in ok.detail
    monkeypatch.setattr(checks, "http_ok", lambda url: False)
    bad = checks.provider_key(s)
    assert not bad.ok and "ollama serve" in bad.hint
