"""Check that everything is ready before a real chat.

    uv run python -m src.deployment.preflight            # settings, user, key, Docker services; backend if running
    uv run python -m src.deployment.preflight --smoke    # also: memory round trip, one chat, one tool call (model calls)

The launcher (`scripts/deploy.py`) runs the same checks around start-up: the static ones before it
starts anything, the backend's own `/readyz` before it prints the URLs. Exit code 1 when a required
check fails; optional ones (Grafana, Tempo, ...) only warn.
"""

import argparse
import sys
import time

from src.config import Settings
from src.deployment import checks
from src.deployment.checks import Check

BACKEND_URL = "http://127.0.0.1:8000"


def load_settings() -> tuple[Settings | None, Check | None]:
    """The settings, or the one failure that explains why they cannot be loaded."""
    try:
        from src.config import settings

        return settings, None
    except Exception as e:  # noqa: BLE001 - a missing setting raises RuntimeError naming it
        return None, checks.fail("settings", True, str(e), "fix settings.json or .env")


def wait_ready(
    base_url: str, timeout: float, alive=lambda: True, pause: float = 2.0
) -> list[Check]:
    """Poll the backend's `/readyz` until everything is ready, the time is up or `alive()` is False.
    Returns the last report."""
    deadline = time.monotonic() + timeout
    while True:
        report = checks.readiness(base_url)
        if not checks.failed(report) or time.monotonic() >= deadline or not alive():
            return report
        time.sleep(pause)


def report(title: str, results: list[Check]) -> bool:
    """Print a table. True when no required check failed."""
    print(f"{title}\n{checks.table(results)}\n", flush=True)
    return not checks.failed(results, required=True)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--smoke", action="store_true", help="also run the model-backed smoke test")
    parser.add_argument("--backend", default=BACKEND_URL, help="backend URL (default %(default)s)")
    args = parser.parse_args(argv)

    s, problem = load_settings()
    if s is None:
        return 0 if report("Preflight", [problem]) else 1
    ok = report("Preflight (before start)", checks.static_checks(s))
    running = checks.readiness(args.backend)
    answers = running[0].name != "backend ready"  # that name means: no answer from /readyz
    if args.smoke or answers:
        ok &= report("Backend", running)
    if args.smoke:
        if checks.failed(running, required=True):
            print("smoke test skipped: the backend is not ready (start it first)\n")
            return 1
        from src.deployment.smoke import smoke_checks

        ok &= report("Smoke test", smoke_checks(s, args.backend))
    print("READY" if ok else "NOT READY (see FAIL lines)")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
