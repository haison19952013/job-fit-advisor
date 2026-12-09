"""The public demo: web sign-in users, the launcher's tunnel flag and the checks that keep an open
service from getting a public address. No network, no cloudflared, no Docker."""

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from src.backend.harness.users import UserStore
from src.deployment import add_user as add_user_cli
from src.deployment import checks, launcher, preflight, tunnel
from src.deployment.web_users import hash_password, set_web_user, verify_password

ROOT = Path(__file__).resolve().parents[1]


# ---- web users ----------------------------------------------------------------------------------


def test_a_password_checks_only_against_its_own_hash():
    stored = hash_password("correct horse")
    assert stored.startswith("scrypt$16384$8$1$")
    assert verify_password("correct horse", stored)
    assert not verify_password("correct horsf", stored)
    assert not verify_password("", stored)
    assert not verify_password("correct horse", "plain-text")  # not our format
    assert hash_password("correct horse") != stored  # a fresh salt each time


def test_the_hash_in_the_frontend_fixture_is_ours():
    """The same file is read by the TypeScript tests, so the two sides agree on the format."""
    fixture = json.loads((ROOT / "tests" / "fixtures" / "web_users.json").read_text("utf-8"))
    assert verify_password("fixture-password", fixture["fixture"]["password"])


def test_set_web_user_writes_the_hash_and_key_not_the_password(tmp_path):
    path = tmp_path / "web_users.json"
    set_web_user(path, "alice", "alice-password", "key-" * 8, "Alice")
    set_web_user(path, "bob", "bob-password", "other-key" * 4)
    raw = json.loads(path.read_text("utf-8"))
    assert set(raw) == {"alice", "bob"}
    assert "alice-password" not in path.read_text("utf-8")
    assert verify_password("alice-password", raw["alice"]["password"])
    assert raw["alice"]["api_key"] == "key-" * 8 and raw["alice"]["name"] == "Alice"


@pytest.mark.parametrize("user_id", ["", "a b", "../x", "-x", "x" * 65])
def test_a_user_id_the_session_cookie_cannot_hold_is_refused(tmp_path, user_id):
    with pytest.raises(ValueError, match="user id"):
        set_web_user(tmp_path / "w.json", user_id, "long-enough-password", "k" * 20)


def test_a_short_password_is_refused(tmp_path):
    with pytest.raises(ValueError, match="at least"):
        set_web_user(tmp_path / "w.json", "alice", "short", "k" * 20)
    assert not (tmp_path / "w.json").exists()


# ---- add_user.py --web-login --------------------------------------------------------------------


def run_cli(monkeypatch, tmp_path, argv, password="a-good-password"):
    settings = SimpleNamespace(
        users_file=tmp_path / "users.json", web_users_file=tmp_path / "web_users.json"
    )
    monkeypatch.setattr(add_user_cli, "settings", settings)
    monkeypatch.setenv("TEST_PASSWORD", password)
    code = add_user_cli.main([*argv, "--web-login", "--password-env", "TEST_PASSWORD"])
    return code, settings


def test_two_web_users_get_their_own_key_and_scopes(monkeypatch, tmp_path):
    """The point of the demo: what a signed-in user may do is what the backend allows their key."""
    assert run_cli(monkeypatch, tmp_path, ["alice"])[0] == 0
    code, settings = run_cli(
        monkeypatch, tmp_path, ["bob", "--scopes", "cv:read,jd:read"], password="bobs-password"
    )
    assert code == 0
    web = json.loads(settings.web_users_file.read_text("utf-8"))
    store = UserStore(settings.users_file)
    assert store.lookup(web["alice"]["api_key"]) == "alice"
    assert store.lookup(web["bob"]["api_key"]) == "bob"
    assert "email:send" in store.scopes_of("alice")
    assert store.scopes_of("bob") == {"cv:read", "jd:read"}
    assert verify_password("bobs-password", web["bob"]["password"])


def test_a_bad_password_leaves_no_half_made_user(monkeypatch, tmp_path, capsys):
    code, settings = run_cli(monkeypatch, tmp_path, ["alice"], password="short")
    assert code == 1
    assert not settings.users_file.exists() and not settings.web_users_file.exists()
    assert "password" in capsys.readouterr().err


def test_an_existing_user_needs_rotate_for_a_web_login(monkeypatch, tmp_path):
    assert run_cli(monkeypatch, tmp_path, ["alice"])[0] == 0
    assert run_cli(monkeypatch, tmp_path, ["alice"])[0] == 1  # the old key cannot be recovered
    assert run_cli(monkeypatch, tmp_path, ["alice", "--rotate"])[0] == 0


# ---- the launcher's environment for the frontend ---------------------------------------------------


def web_settings(tmp_path, with_file=True):
    path = tmp_path / "web_users.json"
    if with_file:
        path.write_text("{}", encoding="utf-8")
    limits = SimpleNamespace(frontend_request_timeout_s=300, max_upload_bytes=5242880)
    return SimpleNamespace(
        backend_url="http://127.0.0.1:8000", limits=limits, web_users_file=path, next_port=8502
    )


def test_login_mode_gives_the_frontend_no_single_user_key(monkeypatch, tmp_path):
    monkeypatch.setattr(launcher, "frontend_env", lambda: {"USER_API_KEY": "the-single-key"})
    env = launcher.next_env(web_settings(tmp_path), ("app.trycloudflare.com",))
    assert "USER_API_KEY" not in env and "the-single-key" not in json.dumps(env)
    assert env["WEB_USERS_FILE"].endswith("web_users.json")
    assert env["PUBLIC_HOSTS"] == "app.trycloudflare.com"
    assert len(env["SESSION_SECRET"]) >= 32


def test_the_session_secret_is_new_every_start(tmp_path):
    a = launcher.next_env(web_settings(tmp_path))["SESSION_SECRET"]
    b = launcher.next_env(web_settings(tmp_path))["SESSION_SECRET"]
    assert a != b


def test_without_the_file_the_frontend_stays_single_user(monkeypatch, tmp_path):
    monkeypatch.setattr(launcher, "frontend_env", lambda: {"USER_API_KEY": "k1"})
    env = launcher.next_env(web_settings(tmp_path, with_file=False))
    assert env["USER_API_KEY"] == "k1"
    assert not {"WEB_USERS_FILE", "SESSION_SECRET", "PUBLIC_HOSTS"} & set(env)


def test_tunnel_refuses_streamlit_and_a_missing_login(monkeypatch, tmp_path, capsys):
    def no_spawn(*a, **k):
        raise AssertionError("must not start a process")

    monkeypatch.setattr(launcher, "spawn", no_spawn)
    assert launcher.main(["--tunnel", "--frontend", "streamlit", "--no-preflight"]) == 1
    assert "Next.js" in capsys.readouterr().err

    # Next.js without any web user: the backend starts (faked), the tunnels must not
    started = []
    fake_backend = SimpleNamespace(poll=lambda: None)
    monkeypatch.setattr(
        launcher, "spawn", lambda name, cmd, **k: started.append(name) or fake_backend
    )
    monkeypatch.setattr(launcher, "wait_healthy", lambda *a, **k: True)
    monkeypatch.setattr(launcher, "stop", lambda procs: None)
    settings = web_settings(tmp_path, with_file=False)
    settings.frontend = "next"
    monkeypatch.setattr("src.config.settings", settings)
    assert launcher.main(["--tunnel", "--frontend", "next", "--no-preflight"]) == 1
    assert started == ["backend"]  # no tunnel and no frontend
    assert "sign-in" in capsys.readouterr().err


# ---- tunnels ----------------------------------------------------------------------------------


def test_the_tunnel_address_is_read_from_cloudflareds_log():
    line = "INF |  https://rapid-blue-fox-123.trycloudflare.com                |"
    assert tunnel.url_in(line) == "https://rapid-blue-fox-123.trycloudflare.com"
    assert tunnel.url_in("INF Requesting new quick Tunnel on trycloudflare.com...") is None
    assert tunnel.url_in("https://evil.example/trycloudflare.com") is None
    assert (
        tunnel.url_in("https://x.trycloudflare.com.evil.example") == "https://x.trycloudflare.com"
    )


def test_a_tunnel_waits_for_its_address_and_reports_the_host(monkeypatch):
    monkeypatch.setattr(tunnel.shutil, "which", lambda name: "/bin/cloudflared")
    seen = {}

    def spawn(name, cmd, on_line=None, **k):
        seen.update(name=name, cmd=cmd)
        on_line("INF Requesting new quick Tunnel\n")
        on_line("INF |  https://a-b-c.trycloudflare.com |\n")
        return SimpleNamespace(poll=lambda: None, terminate=lambda: None)

    t = tunnel.start_tunnel("Grafana", 3000, spawn, timeout_s=1)
    assert (t.url, t.host, t.port) == (
        "https://a-b-c.trycloudflare.com",
        "a-b-c.trycloudflare.com",
        3000,
    )
    assert seen["name"] == "tunnel-grafana"
    assert seen["cmd"][-2:] == [
        "--url",
        "http://127.0.0.1:3000",
    ]  # the local address, never the backend's


def test_a_tunnel_without_an_address_fails_and_is_stopped(monkeypatch):
    monkeypatch.setattr(tunnel.shutil, "which", lambda name: "/bin/cloudflared")
    ended = []

    def spawn(name, cmd, on_line=None, **k):
        return SimpleNamespace(poll=lambda: 1, terminate=lambda: ended.append(name))

    with pytest.raises(RuntimeError, match="no tunnel address"):
        tunnel.start_tunnel("App", 8502, spawn, timeout_s=0.05)
    assert ended == ["tunnel-app"]


def test_cloudflared_missing_says_how_to_install_it(monkeypatch):
    monkeypatch.setattr(tunnel.shutil, "which", lambda name: None)
    with pytest.raises(FileNotFoundError, match="winget"):
        tunnel.cloudflared_command(8502)


def test_only_the_app_and_the_monitoring_dashboards_are_tunnelled():
    assert dict(tunnel.MONITOR_SERVICES) == {"Grafana": 3000, "Mailpit": 8025, "Qdrant": 6333}
    assert (
        8000 not in dict(tunnel.MONITOR_SERVICES).values()
    )  # the backend trusts the frontend's key


# ---- the checks before a public address -----------------------------------------------------------


@pytest.mark.parametrize(("status", "ok"), [(401, True), (403, True), (200, False), (302, False)])
def test_a_service_that_answers_without_credentials_stops_the_launch(monkeypatch, status, ok):
    monkeypatch.setattr(checks, "http_status", lambda url, basic=None: status)
    check = checks.service_is_protected("Grafana", "http://x", "GRAFANA_ADMIN_PASSWORD")
    assert check.ok is ok and check.required
    if not ok:
        assert "compose.public.yaml" in check.hint and "GRAFANA_ADMIN_PASSWORD" in check.hint


def test_a_service_that_is_not_running_only_warns(monkeypatch):
    monkeypatch.setattr(checks, "http_status", lambda url, basic=None: None)
    check = checks.service_is_protected("Qdrant", "http://x", "QDRANT_API_KEY")
    assert not check.ok and not check.required


def test_every_exposed_service_is_one_the_launcher_tunnels():
    assert {label for label, _url, _var in checks.EXPOSED_SERVICES} == {
        label for label, _port in tunnel.MONITOR_SERVICES
    }


def test_the_tunnel_checks_need_cloudflared_users_and_closed_services(monkeypatch, tmp_path):
    monkeypatch.setattr(checks.shutil, "which", lambda name: None)
    monkeypatch.setattr(checks, "http_status", lambda url, basic=None: 200)
    s = web_settings(tmp_path, with_file=False)
    got = {c.name: c for c in checks.tunnel_checks(s, "next")}
    assert not got["cloudflared installed"].ok
    assert not got["web sign-in users"].ok
    assert not got["Mailpit asks for credentials"].ok
    assert got["tunnel serves Next.js"].ok

    monkeypatch.setattr(checks.shutil, "which", lambda name: "/bin/cloudflared")
    monkeypatch.setattr(checks, "http_status", lambda url, basic=None: 401)
    s.web_users_file.write_text(json.dumps({"alice": {}, "bob": {}}), encoding="utf-8")
    got = {c.name: c for c in checks.tunnel_checks(s, "next")}
    assert all(c.ok for c in got.values())
    assert got["web sign-in users"].detail == "alice, bob"
    assert not {c.name: c for c in checks.tunnel_checks(s, "streamlit")}["tunnel serves Next.js"].ok


def test_the_single_user_in_env_is_optional_when_a_web_login_exists(tmp_path, monkeypatch):
    from tests.test_deployment import fake_node, fake_settings

    monkeypatch.setattr(checks, "http_ok", lambda url: False)
    monkeypatch.setattr(checks, "tcp_open", lambda host, port: False)
    fake_node(monkeypatch, None)
    s = fake_settings(
        tmp_path,
        user_id=None,
        user_api_key=None,
        app_db=str(tmp_path / "app.db"),
        search_api_key=None,
    )
    s.web_users_file.write_text("{}", encoding="utf-8")
    required = {
        c.name: c.required
        for c in checks.static_checks(s, frontend="next")
        if c.name.startswith("user")
    }
    assert required == {"user in .env": False, "user and scopes": False}
    # Streamlit has no login: it still needs the single user
    required = {
        c.name: c.required
        for c in checks.static_checks(s, frontend="streamlit")
        if c.name.startswith("user")
    }
    assert required == {"user in .env": True, "user and scopes": True}


def test_the_preflight_report_names_tunnel_failures(monkeypatch, tmp_path):
    monkeypatch.setattr(checks.shutil, "which", lambda name: None)
    monkeypatch.setattr(preflight, "load_settings", lambda: (web_settings(tmp_path, False), None))
    monkeypatch.setattr(
        checks,
        "static_checks",
        lambda s, ports=(), frontend=None, tunnel=False: (
            checks.tunnel_checks(s, frontend or "next") if tunnel else []
        ),
    )
    monkeypatch.setattr(checks, "http_status", lambda url, basic=None: 200)
    assert not launcher.preflight_before_start("next", tunnel=True)
    assert launcher.preflight_before_start("next", tunnel=False)


# ---- the compose override ---------------------------------------------------------------------


def test_the_public_compose_file_closes_what_the_local_one_leaves_open():
    text = (ROOT / "src" / "deployment" / "compose.public.yaml").read_text("utf-8")
    assert 'GF_AUTH_ANONYMOUS_ENABLED: "false"' in text
    for var in ("GRAFANA_ADMIN_PASSWORD", "MAILPIT_UI_AUTH", "QDRANT_API_KEY"):
        assert f"${{{var}:?" in text  # no default: it refuses to start without one
    assert "QDRANT__SERVICE__API_KEY" in text and "MP_UI_AUTH" in text
    # every published port is loopback only: the base file sets it, the override adds no ports
    assert "ports:" not in text and '"0.0.0.0' not in text
    base = (ROOT / "src" / "deployment" / "compose.yaml").read_text("utf-8")
    ports = [line for line in base.splitlines() if line.strip().startswith("ports:")]
    assert len(ports) == 5 and all('"127.0.0.1:' in line for line in ports)
    assert '"0.0.0.0' not in base


def test_a_grafana_that_kept_its_first_password_stops_the_launch(monkeypatch):
    seen = {}

    def status(url, basic=None):
        seen.update(url=url, basic=basic)
        return 200  # admin/admin was accepted

    monkeypatch.setattr(checks, "http_status", status)
    check = checks.grafana_default_login_refused()
    assert not check.ok and check.required
    assert seen["basic"] == ("admin", "admin") and "force-recreate" in check.hint

    monkeypatch.setattr(checks, "http_status", lambda url, basic=None: 401)
    assert checks.grafana_default_login_refused().ok
    monkeypatch.setattr(checks, "http_status", lambda url, basic=None: None)
    check = checks.grafana_default_login_refused()
    assert not check.ok and not check.required  # not running: nothing to expose
