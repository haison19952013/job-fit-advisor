"""Start the backend (:8000) and a frontend with one command.

    uv run python scripts/deploy.py                  (a shim for this module; the frontend from settings.json)
    uv run python scripts/deploy.py --frontend next  (the Next.js frontend, :8502; build it first, see below)
    uv run python scripts/deploy.py --smoke          (also use the stack once: memory, a chat, a tool call)
    uv run python scripts/deploy.py --no-preflight   (skip the readiness checks)
    uv run python scripts/deploy.py --tunnel         (also public cloudflared addresses, see tunnel.py)

Frontends: `streamlit` (src/frontend, :8501), `next` (src/frontend-js, :8502, served from its build:
`cd src/frontend-js && npm ci && npm run build` once, and again after changing it) and `next-dev`
(the same with `next dev`, which compiles on demand and needs no build).

Before starting it checks settings, the user, the model key and the Docker services; before printing
the URLs it waits for the backend's /readyz (src/deployment/preflight.py).

They stay separate processes that meet only over HTTP (plan section 12.2). Ctrl+C stops both;
if either one exits on its own, the other is stopped too.
"""

import argparse
import os
import re
import secrets
import shutil
import subprocess
import sys
import threading
import time
import urllib.request
from pathlib import Path

from src.deployment.tunnel import MONITOR_SERVICES, Tunnel, start_tunnel
from src.paths import FRONTEND_JS_DIR

ROOT = (
    Path(__file__).resolve().parents[2]
)  # cwd for children, so relative paths like app.db land in the repo
WEB_DIR = FRONTEND_JS_DIR
NEXT_BIN = WEB_DIR / "node_modules" / "next" / "dist" / "bin" / "next"
BACKEND_PORT = 8000
BACKEND_URL = f"http://127.0.0.1:{BACKEND_PORT}"
FRONTENDS = ("streamlit", "next", "next-dev")
FRONTEND_HEALTH_TIMEOUT_S = 90.0  # a cold `next dev` compiles the first page on demand
# What a child must not inherit unless it needs it: provider and service keys, tokens, secrets.
_SECRET_NAME = re.compile(r"(_API_KEY|_SECRET|_TOKEN|_PASSWORD)$", re.IGNORECASE)


def _pump(name: str, proc: subprocess.Popen, on_line=None) -> None:
    for line in proc.stdout:
        if on_line is not None:
            on_line(line)
        text = f"[{name}] {line.rstrip()}"
        try:
            print(text, flush=True)
        except UnicodeEncodeError:
            # A console that cannot show a character (Next.js prints "▲"). If this thread died, the
            # child's output pipe would fill up and the child would block.
            encoding = getattr(sys.stdout, "encoding", None) or "ascii"
            print(text.encode(encoding, "replace").decode(encoding), flush=True)


def spawn(
    name: str,
    cmd: list[str],
    extra_env: dict[str, str] | None = None,
    cwd: Path = ROOT,
    drop_secrets: bool = False,
    kill_tree: bool = False,
    on_line=None,
) -> subprocess.Popen:
    """Start `cmd`, merging stderr into stdout and printing each line prefixed with `[name]`.
    `on_line(line)` sees every line first (the tunnel code reads its address that way).

    `drop_secrets` starts the child without the launcher's own `*_API_KEY`-style variables (it gets
    only what `extra_env` hands it); `kill_tree` makes `stop()` end its child processes too."""
    inherited = {
        k: v for k, v in os.environ.items() if not (drop_secrets and _SECRET_NAME.search(k))
    }
    env = {**inherited, "PYTHONUNBUFFERED": "1", "PYTHONIOENCODING": "utf-8", **(extra_env or {})}
    proc = subprocess.Popen(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=env,
        cwd=cwd,
    )
    pump = threading.Thread(target=_pump, args=(name, proc, on_line), daemon=True)
    pump.start()
    proc.pump = pump  # type: ignore[attr-defined]  # joined in stop() so no tail output is lost
    proc.kill_tree = kill_tree  # type: ignore[attr-defined]
    return proc


def wait_healthy(url: str, timeout: float = 60.0, proc: subprocess.Popen | None = None) -> bool:
    """Poll `url` until it answers 200. Returns False on timeout or if `proc` has exited."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if proc is not None and proc.poll() is not None:
            return False
        try:
            with urllib.request.urlopen(url, timeout=2) as r:
                if r.status == 200:
                    return True
        except OSError:
            pass
        time.sleep(0.5)
    return False


def frontend_env() -> dict[str, str]:
    """The frontend is a separate process that cannot read `.env`: hand it its user and API key."""
    from src.config import settings  # imported here so tests of spawn() need no settings

    if settings.user_api_key is None:
        print(
            "[launcher] no USER_API_KEY in .env, so the frontend will get 401 from the backend. "
            "Create a user with: uv run python scripts/add_user.py demo-user",
            file=sys.stderr,
        )
        return {"USER_ID": settings.user_id} if settings.user_id else {}
    env = {"USER_API_KEY": settings.user_api_key.get_secret_value()}
    return {"USER_ID": settings.user_id, **env} if settings.user_id else env


def frontend_port(kind: str, settings) -> int:
    return settings.next_port if kind in ("next", "next-dev") else settings.streamlit_port


def next_command(kind: str, port: int) -> list[str]:
    """`node .../next start` (or `dev`), run directly: through `npm` on Windows a `cmd` wrapper sits
    between us and node, and stopping the launcher would leave node running."""
    node = shutil.which("node")
    if node is None:
        raise FileNotFoundError("node was not found on PATH (the preflight check says so too)")
    verb = "dev" if kind == "next-dev" else "start"
    return [node, str(NEXT_BIN), verb, "-H", "127.0.0.1", "-p", str(port)]


def login_enabled(settings) -> bool:
    """The Next.js frontend asks for a sign-in exactly when the web users file exists."""
    return settings.web_users_file.exists()


def next_env(
    settings, public_hosts: tuple[str, ...] = (), session_secret: str | None = None
) -> dict[str, str]:
    """All the Next.js server gets: the backend and the limits it enforces before a call reaches the
    backend, plus one of two ways to know whose key to add to a backend call (it never sends a key to
    the browser):

    - the web users file exists: login mode. The server gets the file's path and a fresh random secret
      that signs the session cookie (new every start, so a restart signs everyone out), and the
      public host names a tunnel serves it under. It gets no single-user key;
    - otherwise: the one user's `USER_API_KEY` from `.env`, and no public host (the frontend refuses
      to start with a public host and no login).

    No user id: the backend knows the user from the key."""
    env = {
        "BACKEND_URL": settings.backend_url,
        "REQUEST_TIMEOUT_S": str(settings.limits.frontend_request_timeout_s),
        "MAX_UPLOAD_BYTES": str(settings.limits.max_upload_bytes),
        "NEXT_TELEMETRY_DISABLED": "1",
    }
    if public_hosts:
        env["PUBLIC_HOSTS"] = ",".join(public_hosts)
    if login_enabled(settings):
        return {
            **env,
            "WEB_USERS_FILE": str(settings.web_users_file),
            "SESSION_SECRET": session_secret or secrets.token_urlsafe(32),
        }
    key = frontend_env().get("USER_API_KEY")  # prints a warning when there is none
    return {**env, "USER_API_KEY": key} if key else env


def start_frontend(
    kind: str, settings, public_hosts: tuple[str, ...] = ()
) -> tuple[subprocess.Popen, str]:
    """Start the chosen frontend. Returns the process and the URL to print."""
    port = frontend_port(kind, settings)
    if kind == "streamlit":
        proc = spawn(
            "frontend",
            [
                sys.executable,
                "-m",
                "streamlit",
                "run",
                str(ROOT / "src" / "frontend" / "Chat.py"),
                "--server.port",
                str(port),
                "--server.address",
                "127.0.0.1",
                "--server.headless",
                "true",
            ],
            extra_env=frontend_env(),
        )
    else:
        # Its own folder is the working directory, so Next.js reads no `.env` of the repository, and
        # the launcher's other secrets (model keys) are not handed on.
        proc = spawn(
            "frontend",
            next_command(kind, port),
            extra_env=next_env(settings, public_hosts),
            cwd=WEB_DIR,
            drop_secrets=True,
            kill_tree=True,
        )
    return proc, f"http://localhost:{port}"


def _end_tree(p: subprocess.Popen) -> None:
    """On Windows `terminate()` ends only that process; `taskkill /T` ends its children as well."""
    subprocess.run(["taskkill", "/PID", str(p.pid), "/T", "/F"], capture_output=True, check=False)


def stop(procs: list[subprocess.Popen]) -> None:
    for p in procs:
        if p.poll() is None:
            if getattr(p, "kill_tree", False) and sys.platform == "win32":
                _end_tree(p)
            else:
                p.terminate()
    for p in procs:
        try:
            p.wait(timeout=10)
        except subprocess.TimeoutExpired:
            p.kill()
        pump = getattr(p, "pump", None)
        if pump is not None:
            pump.join(timeout=5)


def preflight_before_start(frontend: str | None = None, tunnel: bool = False) -> bool:
    """The checks that need nothing running. False (after printing why) when a required one fails.
    `frontend` is the one this run will start (default: the setting); `tunnel` adds the checks for
    public addresses."""
    from src.deployment import checks, preflight

    settings, problem = preflight.load_settings()
    if settings is None:
        return preflight.report("Preflight", [problem])
    kind = frontend or settings.frontend
    ports = (BACKEND_PORT, frontend_port(kind, settings))
    results = checks.static_checks(settings, ports, frontend=kind, tunnel=tunnel)
    return preflight.report("Preflight (before start)", results)


def preflight_ready(backend: subprocess.Popen, smoke: bool) -> bool:
    """Wait for the backend's /readyz, print it, and with `smoke` also use it once."""
    from src.config import settings
    from src.deployment import preflight

    print("Waiting for the backend to be ready (memory loads its model in the background)...")
    results = preflight.wait_ready(
        BACKEND_URL, settings.limits.readiness_timeout_s, alive=lambda: backend.poll() is None
    )
    ok = preflight.report("Backend", results)
    if smoke and ok:
        from src.deployment.smoke import smoke_checks

        ok = preflight.report("Smoke test", smoke_checks(settings, BACKEND_URL))
    return ok


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--smoke", action="store_true", help="after start-up, run the smoke test")
    parser.add_argument("--no-preflight", action="store_true", help="skip every readiness check")
    parser.add_argument(
        "--tunnel",
        action="store_true",
        help="also open public cloudflared addresses for the app, Grafana, Mailpit and Qdrant",
    )
    parser.add_argument(
        "--frontend",
        choices=FRONTENDS,
        help="which frontend to start (default: `frontend` in settings.json)",
    )
    args = parser.parse_args(argv)
    if args.tunnel and args.frontend == "streamlit":
        print("--tunnel serves the Next.js frontend (it has the sign-in).", file=sys.stderr)
        return 1
    if not args.no_preflight and not preflight_before_start(args.frontend, args.tunnel):
        print("Not starting: fix the FAIL lines above (or use --no-preflight).", file=sys.stderr)
        return 1
    procs: list[subprocess.Popen] = []
    try:
        backend = spawn("backend", [sys.executable, str(ROOT / "src" / "backend" / "app.py")])
        procs.append(backend)
        if not wait_healthy(f"{BACKEND_URL}/healthz", proc=backend):
            print("Backend failed to start.", file=sys.stderr)
            return 1
        if not args.no_preflight and not preflight_ready(backend, args.smoke):
            print("Not starting the frontend: the backend is not ready.", file=sys.stderr)
            return 1

        from src.config import settings

        kind = args.frontend or settings.frontend
        tunnels: list[Tunnel] = []
        if args.tunnel:
            if kind == "streamlit" or not login_enabled(settings):
                print(
                    "Not opening tunnels: they need the Next.js frontend with a sign-in "
                    "(create users with scripts/add_user.py --web-login).",
                    file=sys.stderr,
                )
                return 1
            # The app's address first: the frontend must know its public host name when it starts.
            ui = start_tunnel("App", frontend_port(kind, settings), spawn)
            tunnels.append(ui)
            procs.append(ui.process)
        frontend, frontend_url = start_frontend(kind, settings, tuple(t.host for t in tunnels))
        procs.append(frontend)
        if kind != "streamlit":
            # The Next.js server's own /api/health asks the backend, so a 200 proves the whole chain:
            # this server, its key and the backend (a 500 names the setting that is missing).
            port = frontend_port(kind, settings)
            if not wait_healthy(
                f"http://127.0.0.1:{port}/api/health", FRONTEND_HEALTH_TIMEOUT_S, proc=frontend
            ):
                print(
                    "The Next.js frontend did not come up (see the [frontend] log).",
                    file=sys.stderr,
                )
                return 1
        for label, port in MONITOR_SERVICES if args.tunnel else ():
            tunnels.append(start_tunnel(label, port, spawn))
            procs.append(tunnels[-1].process)
        print(f"\nBackend:  {BACKEND_URL}/docs\nFrontend: {frontend_url}")
        if tunnels:
            print("Public (new every run; sign in with a user from the web users file):")
            for t in tunnels:
                print(f"  {t.label + ':':9} {t.url}")
        print()

        while all(p.poll() is None for p in procs):
            time.sleep(1)
        print("A process exited; shutting down.", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 0
    finally:
        stop(procs)


if __name__ == "__main__":
    sys.exit(main())
