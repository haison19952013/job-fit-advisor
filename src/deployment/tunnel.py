"""Public addresses for the demo: one Cloudflare quick tunnel per service (`cloudflared`).

    uv run python scripts/deploy.py --tunnel

A quick tunnel needs no account: `cloudflared tunnel --url http://127.0.0.1:PORT` prints a random
`https://<words>.trycloudflare.com` address that forwards to that local port, and it changes every run.
What is exposed, and what stands in front of each:

    UI       the Next.js frontend (:8502)   the app's own sign-in (data/web_users.json), see SPEC
    Grafana  the harness dashboard (:3000)  its own login (src/deployment/compose.public.yaml)
    Mailpit  the caught mail (:8025)        basic auth (MP_UI_AUTH, same override file)
    Qdrant   the notes dashboard (:6333)    API key (QDRANT_API_KEY, same override file)

The backend (:8000), Prometheus, Tempo and the SMTP port are never tunnelled: the backend only
accepts the key the frontend server holds, so it must not be reachable from outside.
"""

import re
import shutil
import subprocess
import threading
from collections.abc import Callable
from dataclasses import dataclass

TUNNEL_URL = re.compile(r"https://[a-z0-9][a-z0-9-]*\.trycloudflare\.com")
URL_TIMEOUT_S = 45.0

# What is tunnelled besides the UI: (label, local port). Ports are the ones in compose.yaml.
MONITOR_SERVICES: tuple[tuple[str, int], ...] = (
    ("Grafana", 3000),
    ("Mailpit", 8025),
    ("Qdrant", 6333),
)


@dataclass(frozen=True)
class Tunnel:
    label: str
    port: int
    url: str
    process: subprocess.Popen

    @property
    def host(self) -> str:
        return self.url.removeprefix("https://")


def url_in(line: str) -> str | None:
    """The tunnel address in one line of cloudflared's log, or None."""
    match = TUNNEL_URL.search(line)
    return match.group(0) if match else None


def cloudflared_command(port: int) -> list[str]:
    exe = shutil.which("cloudflared")
    if exe is None:
        raise FileNotFoundError(
            "cloudflared was not found on PATH (winget install Cloudflare.cloudflared)"
        )
    # --no-autoupdate: it must not replace itself in the middle of a demo
    return [exe, "tunnel", "--no-autoupdate", "--url", f"http://127.0.0.1:{port}"]


def start_tunnel(
    label: str,
    port: int,
    spawn: Callable[..., subprocess.Popen],
    timeout_s: float = URL_TIMEOUT_S,
) -> Tunnel:
    """Start one quick tunnel and wait for its address. Raises RuntimeError when none appears.

    `spawn` is the launcher's (it prints each line as `[tunnel-<label>] ...`); the address is picked
    out of those lines as they arrive."""
    found: dict[str, str] = {}
    ready = threading.Event()

    def on_line(line: str) -> None:
        url = url_in(line)
        if url and "url" not in found:
            found["url"] = url
            ready.set()

    proc = spawn(f"tunnel-{label.lower()}", cloudflared_command(port), on_line=on_line)
    if not ready.wait(timeout_s) or proc.poll() is not None:
        proc.terminate()
        raise RuntimeError(f"no tunnel address for {label} (see the [tunnel-{label.lower()}] log)")
    return Tunnel(label, port, found["url"], proc)
