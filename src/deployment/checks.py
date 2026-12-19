"""Preflight checks: is everything ready before the first real chat?

Each check is a plain function that returns a `Check` and never raises, so they run without Docker
or a model in tests. `required` ones stop the launcher; the others only warn (observability).
"""

import base64
import json
import re
import shutil
import socket
import subprocess
import urllib.error
import urllib.request
from dataclasses import dataclass
from urllib.parse import urlparse

from src.backend.harness.policy import CANDIDATE_SCOPES
from src.backend.harness.users import UserStore
from src.backend.services.database import check_file
from src.config import Settings
from src.paths import FRONTEND_JS_DIR, ROOT

FRONTEND_JS_REL = FRONTEND_JS_DIR.relative_to(ROOT).as_posix()  # for the hints

# Ports the Docker stack publishes (src/deployment/compose.yaml); Qdrant and Tempo come from settings.
PROMETHEUS = "http://localhost:9090/-/ready"
GRAFANA = "http://localhost:3000/api/health"
TIMEOUT_S = 2.0


@dataclass(frozen=True)
class Check:
    name: str
    ok: bool
    required: bool
    detail: str = ""
    hint: str = ""


def okay(name: str, required: bool, detail: str = "") -> Check:
    return Check(name, True, required, detail)


def fail(name: str, required: bool, detail: str, hint: str) -> Check:
    return Check(name, False, required, detail, hint)


def tcp_open(host: str, port: int) -> bool:
    try:
        with socket.create_connection((host, port), timeout=TIMEOUT_S):
            return True
    except OSError:
        return False


def http_ok(url: str) -> bool:
    try:
        with urllib.request.urlopen(url, timeout=TIMEOUT_S) as r:
            return 200 <= r.status < 300
    except OSError:
        return False


def port_free(port: int) -> Check:
    name = f"port {port} free"
    if tcp_open("127.0.0.1", port):
        return fail(
            name,
            True,
            "something is already listening",
            "stop the other process or change the port",
        )
    return okay(name, True)


def user_in_env(s: Settings, required: bool = True) -> Check:
    missing = [n for n, v in (("USER_ID", s.user_id), ("USER_API_KEY", s.user_api_key)) if not v]
    if missing:
        return fail(
            "user in .env",
            required,
            "missing " + ", ".join(missing),
            "uv run python scripts/add_user.py demo-user, then put USER_ID and USER_API_KEY in .env",
        )
    return okay("user in .env", required, s.user_id)


def user_record(s: Settings, required: bool = True) -> Check:
    """The `.env` key must belong to `.env`'s user in users.json, with every scope a chat can need."""
    name = "user and scopes"
    if not s.user_id or not s.user_api_key:
        return fail(name, required, "no user to look up", "set USER_ID and USER_API_KEY first")
    store = UserStore(s.users_file)
    key = s.user_api_key.get_secret_value()
    if store.lookup(key) is None:
        return fail(
            name,
            required,
            f"USER_API_KEY matches no user in {s.users_file.name}",
            "uv run python scripts/add_user.py USER --rotate, and put the new key in .env",
        )
    if store.lookup(key) != s.user_id:
        return fail(
            name,
            required,
            f"the key belongs to {store.lookup(key)!r}, not to USER_ID {s.user_id!r}",
            "make USER_ID and USER_API_KEY come from the same user",
        )
    missing = sorted(CANDIDATE_SCOPES - store.scopes_of(s.user_id))
    if missing:
        return fail(
            name,
            required,
            f"{s.user_id} lacks: {', '.join(missing)}",
            f"add them to this user's scopes in {s.users_file.name}",
        )
    return okay(name, required, f"{s.user_id} holds all {len(CANDIDATE_SCOPES)} scopes")


def provider_key(s: Settings) -> Check:
    """Every provider a role uses must be usable: a key for Gemini and OpenRouter, a running
    server for the local model."""
    name = "models"
    used = s.roles_by_provider()
    for provider, roles in used.items():
        if provider == "ollama":
            base = s.ollama_base_url.rstrip("/")
            if not http_ok(base + "/api/tags"):
                return fail(
                    name,
                    True,
                    f"no answer from Ollama at {base} (used by {', '.join(roles)})",
                    "start Ollama (`ollama serve`) or point those roles at another model",
                )
        elif s.provider_key(provider) is None:
            return fail(
                name,
                True,
                f"{s.key_env_name(provider)} is not set (used by {', '.join(roles)})",
                f"put {s.key_env_name(provider)} in .env",
            )
    return okay(name, True, "; ".join(f"{r}: {s.model_name(r)}" for r in s.models_in_use()))


def qdrant(s: Settings) -> Check:
    name = "Qdrant (long-term memory)"
    if not s.qdrant_url:
        return okay(name, False, "off (qdrant_url is empty)")
    if http_ok(s.qdrant_url.rstrip("/") + "/healthz"):
        return okay(name, True, s.qdrant_url)
    return fail(
        name,
        True,
        f"no answer at {s.qdrant_url}",
        "docker compose -f src/deployment/compose.yaml up -d (or set qdrant_url to empty)",
    )


def tempo(s: Settings) -> Check:
    name = "Tempo (traces)"
    if not s.otlp_endpoint:
        return okay(name, False, "off (otlp_endpoint is empty)")
    url = urlparse(s.otlp_endpoint)
    if tcp_open(url.hostname or "localhost", url.port or 4318):
        return okay(name, False, s.otlp_endpoint)
    return fail(
        name,
        False,
        f"nothing listening at {s.otlp_endpoint}",
        "start the stack; until then the backend logs export errors",
    )


def prometheus() -> Check:
    name = "Prometheus"
    if http_ok(PROMETHEUS):
        return okay(name, False, PROMETHEUS)
    return fail(name, False, "no answer", "start the stack (the Grafana dashboard needs it)")


def grafana() -> Check:
    name = "Grafana"
    if http_ok(GRAFANA):
        return okay(name, False, GRAFANA)
    return fail(name, False, "no answer", "start the stack (dashboard and trace view)")


def mailpit(s: Settings) -> Check:
    name = "SMTP (Mailpit)"
    if tcp_open(s.smtp_host, s.smtp_port):
        return okay(name, False, f"{s.smtp_host}:{s.smtp_port}")
    return fail(
        name, False, f"nothing at {s.smtp_host}:{s.smtp_port}", "an approved send would fail"
    )


def web_search_key(s: Settings) -> Check:
    name = "Tavily search key"
    if s.search_api_key:
        return okay(name, False, "SEARCH_API_KEY is set")
    return fail(
        name,
        False,
        "SEARCH_API_KEY is not set",
        "the Research agent then has only the Google search (set it in .env)",
    )


def app_database(s: Settings) -> Check:
    """app.db is new, or was made by this layout of the tables (it is read, never changed)."""
    name = "app database layout"
    problem = check_file(s.app_db)
    if problem is None:
        return okay(name, True, s.app_db)
    return fail(name, True, problem, f"move or delete {s.app_db} (and its -wal and -shm files)")


NODE_MIN_MAJOR = 24  # the same as "engines" in src/frontend-js/package.json


def _which(name: str) -> str | None:  # one place to fake in tests
    return shutil.which(name)


def _run_for_output(cmd: list[str]) -> str:
    return subprocess.run(
        cmd, capture_output=True, text=True, timeout=TIMEOUT_S * 3, check=False
    ).stdout


def node_version() -> tuple[int, ...] | None:
    """The installed Node's version as numbers, or None when there is none (or it will not answer)."""
    node = _which("node")
    if node is None:
        return None
    try:
        out = _run_for_output([node, "--version"])
    except (OSError, subprocess.SubprocessError):
        return None
    found = re.fullmatch(r"v(\d+)\.(\d+)\.(\d+)\s*", out)
    return tuple(int(n) for n in found.groups()) if found else None


def node_installed(required: bool) -> Check:
    name = "Node.js (Next.js frontend)"
    version = node_version()
    hint = f"install Node {NODE_MIN_MAJOR} or newer (https://nodejs.org)"
    if version is None:
        return fail(name, required, "node was not found", hint)
    text = ".".join(str(n) for n in version)
    if version[0] < NODE_MIN_MAJOR:
        return fail(name, required, f"found {text}, needs {NODE_MIN_MAJOR} or newer", hint)
    return okay(name, required, text)


def frontend_built(required: bool) -> Check:
    """`next start` serves a finished build; the launcher never builds (it takes a minute)."""
    name = "Next.js frontend built"
    if (FRONTEND_JS_DIR / ".next" / "BUILD_ID").is_file():
        return okay(name, required, str(FRONTEND_JS_DIR / ".next"))
    return fail(
        name,
        required,
        "no build found",
        f"cd {FRONTEND_JS_REL} && npm ci && npm run build",
    )


def frontend_dependencies(required: bool) -> Check:
    name = "Next.js frontend installed"
    if (FRONTEND_JS_DIR / "node_modules" / "next" / "dist" / "bin" / "next").is_file():
        return okay(name, required)
    return fail(
        name,
        required,
        "node_modules is missing",
        f"cd {FRONTEND_JS_REL} && npm ci",
    )


def static_checks(
    s: Settings, ports: tuple[int, ...] = (), frontend: str | None = None, tunnel: bool = False
) -> list[Check]:
    """Everything that can be checked before the backend starts. `ports` must be free.

    `frontend` is the one this run will start (default: the setting). The Next.js checks are
    required only when it is the one starting; otherwise they only tell you where it stands."""
    kind = frontend or s.frontend
    uses_next = kind in ("next", "next-dev")
    # With a web sign-in the frontend uses each user's own key, so `.env`'s single user is optional.
    single_user = not (uses_next and s.web_users_file.exists())
    return [
        user_in_env(s, required=single_user),
        user_record(s, required=single_user),
        app_database(s),
        provider_key(s),
        web_search_key(s),
        *(port_free(p) for p in ports),
        qdrant(s),
        tempo(s),
        prometheus(),
        grafana(),
        mailpit(s),
        node_installed(required=uses_next),
        frontend_dependencies(required=uses_next),
        frontend_built(required=kind == "next"),  # `next dev` compiles on demand
        *(tunnel_checks(s, kind) if tunnel else []),
    ]


def readiness(base_url: str) -> list[Check]:
    """The backend's own report (`GET /readyz`) as checks. An unreachable backend is one failure."""
    try:
        with urllib.request.urlopen(f"{base_url}/readyz", timeout=TIMEOUT_S) as r:
            body = json.load(r)
    except urllib.error.HTTPError as e:  # 503 carries the report
        body = json.load(e)
    except (OSError, ValueError):
        return [fail("backend ready", True, "no answer from /readyz", "check the [backend] log")]
    return [
        Check(
            f"backend: {c['name']}",
            c["ok"],
            # memory degrades gracefully (chat works without it), so it only warns
            c["name"] != "long-term memory",
            c["detail"],
            "" if c["ok"] else "wait for it, or check the [backend] log",
        )
        for c in body["checks"]
    ]


def failed(checks: list[Check], required: bool | None = None) -> list[Check]:
    """The checks that did not pass (only the required, or only the optional, ones if asked)."""
    return [c for c in checks if not c.ok and (required is None or c.required == required)]


def table(checks: list[Check]) -> str:
    lines = []
    for c in checks:
        mark = "ok  " if c.ok else ("FAIL" if c.required else "warn")
        lines.append(f"  [{mark}] {c.name}" + (f": {c.detail}" if c.detail else ""))
        if not c.ok and c.hint:
            lines.append(f"         -> {c.hint}")
    return "\n".join(lines)


# ---- public exposure (scripts/deploy.py --tunnel) -----------------------------------------------

# Services that would be reachable from the internet, each with a URL that answers 200 without
# credentials when the service is open: (label, url, the variable that protects it).
EXPOSED_SERVICES = (
    ("Grafana", "http://localhost:3000/api/org", "GRAFANA_ADMIN_PASSWORD"),
    ("Mailpit", "http://localhost:8025/api/v1/info", "MAILPIT_UI_AUTH"),
    ("Qdrant", "http://localhost:6333/collections", "QDRANT_API_KEY"),
)
PUBLIC_STACK_HINT = (
    "docker compose -f src/deployment/compose.yaml -f src/deployment/compose.public.yaml up -d "
    "(with {var} set)"
)


def http_status(url: str, basic: tuple[str, str] | None = None) -> int | None:
    """The HTTP status of a GET (with HTTP basic credentials when given), or None when nothing answers."""
    request = urllib.request.Request(url)
    if basic:
        token = base64.b64encode(f"{basic[0]}:{basic[1]}".encode()).decode()
        request.add_header("Authorization", f"Basic {token}")
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT_S) as r:
            return r.status
    except urllib.error.HTTPError as e:
        return e.code
    except OSError:
        return None


def service_is_protected(label: str, url: str, var: str) -> Check:
    """A service that is about to get a public address must refuse a request without credentials."""
    name = f"{label} asks for credentials"
    status = http_status(url)
    if status is None:
        return fail(
            name, False, "not running, so nothing to show there", PUBLIC_STACK_HINT.format(var=var)
        )
    if status in (401, 403):
        return okay(name, True)
    return fail(
        name,
        True,
        f"answered {status} without credentials: it would be public and open",
        PUBLIC_STACK_HINT.format(var=var),
    )


def grafana_default_login_refused() -> Check:
    """Grafana keeps the admin password in its database from the first start, so a container made
    before the override still accepts admin/admin. Only that known default is tried (one request)."""
    name = "Grafana refuses the default login"
    status = http_status("http://localhost:3000/api/org", basic=("admin", "admin"))
    if status is None:
        return fail(name, False, "not running", "start the public stack first")
    if status == 200:
        return fail(
            name,
            True,
            "admin/admin still works: the container kept its first password",
            "docker compose -f src/deployment/compose.yaml -f src/deployment/compose.public.yaml "
            "up -d --force-recreate grafana (GRAFANA_ADMIN_PASSWORD set in that shell)",
        )
    return okay(name, True)


def web_user_names(s: Settings) -> list[str]:
    try:
        raw = json.loads(s.web_users_file.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    return sorted(raw) if isinstance(raw, dict) else []


def tunnel_checks(s: Settings, frontend: str) -> list[Check]:
    """What --tunnel needs: cloudflared, the Next.js frontend with at least one web user, and every
    exposed service already behind a login (an open one stops the launch)."""
    found = shutil.which("cloudflared") is not None
    users = web_user_names(s)
    return [
        okay("cloudflared installed", True)
        if found
        else fail(
            "cloudflared installed",
            True,
            "cloudflared was not found on PATH",
            "winget install Cloudflare.cloudflared",
        ),
        okay("tunnel serves Next.js", True)
        if frontend != "streamlit"
        else fail("tunnel serves Next.js", True, "Streamlit has no sign-in", "use --frontend next"),
        okay("web sign-in users", True, ", ".join(users))
        if users
        else fail(
            "web sign-in users",
            True,
            f"no users in {s.web_users_file.name}",
            "uv run python scripts/add_user.py alice --web-login",
        ),
        *(service_is_protected(*service) for service in EXPOSED_SERVICES),
        grafana_default_login_refused(),
    ]
