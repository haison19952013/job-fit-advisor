"""Start the backend (:8000) and the Streamlit frontend (:8501) with one command.

    uv run python scripts/deploy.py                 (a shim for this module)
    uv run python scripts/deploy.py --smoke         (also use the stack once: memory, a chat, a tool call)
    uv run python scripts/deploy.py --no-preflight  (skip the readiness checks)

Before starting it checks settings, the user, the model key and the Docker services; before printing
the URLs it waits for the backend's /readyz (src/deployment/preflight.py).

They stay separate processes that meet only over HTTP (plan section 12.2). Ctrl+C stops both;
if either one exits on its own, the other is stopped too.
"""

import argparse
import os
import subprocess
import sys
import threading
import time
import urllib.request
from pathlib import Path

ROOT = (
    Path(__file__).resolve().parents[2]
)  # cwd for children, so relative paths like app.db land in the repo
BACKEND_PORT = 8000
BACKEND_URL = f"http://127.0.0.1:{BACKEND_PORT}"
FRONTEND_PORT = 8501


def _pump(name: str, proc: subprocess.Popen) -> None:
    for line in proc.stdout:
        print(f"[{name}] {line.rstrip()}", flush=True)


def spawn(name: str, cmd: list[str], extra_env: dict[str, str] | None = None) -> subprocess.Popen:
    """Start `cmd`, merging stderr into stdout and printing each line prefixed with `[name]`."""
    env = {**os.environ, "PYTHONUNBUFFERED": "1", "PYTHONIOENCODING": "utf-8", **(extra_env or {})}
    proc = subprocess.Popen(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=env,
        cwd=ROOT,
    )
    pump = threading.Thread(target=_pump, args=(name, proc), daemon=True)
    pump.start()
    proc.pump = pump  # type: ignore[attr-defined]  # joined in stop() so no tail output is lost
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


def stop(procs: list[subprocess.Popen]) -> None:
    for p in procs:
        if p.poll() is None:
            p.terminate()
    for p in procs:
        try:
            p.wait(timeout=10)
        except subprocess.TimeoutExpired:
            p.kill()
        pump = getattr(p, "pump", None)
        if pump is not None:
            pump.join(timeout=5)


def preflight_before_start() -> bool:
    """The checks that need nothing running. False (after printing why) when a required one fails."""
    from src.deployment import checks, preflight

    settings, problem = preflight.load_settings()
    if settings is None:
        return preflight.report("Preflight", [problem])
    return preflight.report(
        "Preflight (before start)", checks.static_checks(settings, (BACKEND_PORT, FRONTEND_PORT))
    )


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
    args = parser.parse_args(argv)
    if not args.no_preflight and not preflight_before_start():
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

        frontend = spawn(
            "frontend",
            [
                sys.executable,
                "-m",
                "streamlit",
                "run",
                str(ROOT / "src" / "frontend" / "Chat.py"),
                "--server.port",
                str(FRONTEND_PORT),
                "--server.headless",
                "true",
            ],
            extra_env=frontend_env(),
        )
        procs.append(frontend)
        print(f"\nBackend:  {BACKEND_URL}/docs\nFrontend: http://localhost:{FRONTEND_PORT}\n")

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
