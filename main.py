"""Start the backend (:8000) and the Streamlit frontend (:8501) with one command.

    uv run python main.py

They stay separate processes that meet only over HTTP (plan section 12.2). Ctrl+C stops both;
if either one exits on its own, the other is stopped too.
"""

import subprocess
import sys
import time
import urllib.request

BACKEND_URL = "http://127.0.0.1:8000"
FRONTEND_PORT = 8501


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


def stop(procs: list[subprocess.Popen]) -> None:
    for p in procs:
        if p.poll() is None:
            p.terminate()
    for p in procs:
        try:
            p.wait(timeout=10)
        except subprocess.TimeoutExpired:
            p.kill()


def main() -> int:
    procs: list[subprocess.Popen] = []
    try:
        backend = subprocess.Popen([sys.executable, "-m", "backend.main"])
        procs.append(backend)
        if not wait_healthy(f"{BACKEND_URL}/healthz", proc=backend):
            print("Backend failed to start.", file=sys.stderr)
            return 1

        frontend = subprocess.Popen(
            [
                sys.executable,
                "-m",
                "streamlit",
                "run",
                "frontend/app.py",
                "--server.port",
                str(FRONTEND_PORT),
                "--server.headless",
                "true",
            ]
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
