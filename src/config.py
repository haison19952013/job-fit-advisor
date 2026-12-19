"""Central settings. `settings.json` (repo root, committed) is the source of truth for every value
that is not a secret; there is no default in this file. `.env` holds only secrets.

Precedence, highest first: real environment variable > `.env` > `settings.json`.
A setting missing from all three stops the program at start-up and says which. A secret-looking key
in `settings.json` is refused (a key must never be committed). Secrets are `SecretStr`, so printing
or logging a Settings object never shows them. Paths live in `src/paths.py`.

    from src.config import settings
    settings.models.advisor                 # "provider:model" for one role (see `Models`)
    settings.build_llm("advisor")           # what to pass as LlmAgent(model=...)

    uv run python -m src.config             # every setting, its value and where it came from
"""

import os
import re
from pathlib import Path
from typing import Literal, get_args

from pydantic import (
    AliasChoices,
    BaseModel,
    ConfigDict,
    Field,
    SecretStr,
    ValidationError,
    field_validator,
)
from pydantic_settings import (
    BaseSettings,
    JsonConfigSettingsSource,
    PydanticBaseSettingsSource,
    SettingsConfigDict,
)

from src.paths import ENV_FILE, ROOT, SETTINGS_FILE

Provider = Literal["gemini", "openrouter", "ollama"]
Role = Literal["advisor", "research", "apply", "scoring", "search"]
ModelKey = Literal["gemini_model", "openrouter_model", "local_model"]
Frontend = Literal["streamlit", "next"]
# How hard an OpenRouter model reasons: "default" sends nothing (the model's own default), "off"
# disables reasoning, the rest are OpenRouter's `reasoning.effort` levels.
ReasoningEffort = Literal["default", "off", "minimal", "low", "medium", "high", "xhigh"]
SECRET_KEY = re.compile(r"key|secret|password|token", re.IGNORECASE)
ENV_ONLY = frozenset(
    {"user_id"}
)  # per-machine identity: .env or the environment, not settings.json


def _secret_keys(data: dict, prefix: str = "") -> list[str]:
    """Names (dotted for nested ones) that look like secrets."""
    found = []
    for key, value in data.items():
        if SECRET_KEY.search(str(key)):
            found.append(prefix + str(key))
        if isinstance(value, dict):
            found += _secret_keys(value, f"{prefix}{key}.")
    return found


class Limits(BaseModel):
    """Caps, timeouts and sizes. Written out in settings.json; no defaults."""

    model_config = ConfigDict(extra="forbid")

    max_jds: int = Field(description="Most job descriptions in one scoring request.")
    concurrency: int = Field(description="Job descriptions scored in parallel.")
    step_timeout_s: float = Field(description="Longest one pipeline step may run (seconds).")
    max_upload_bytes: int = Field(description="Largest uploaded CV or JD file.")
    max_pdf_bytes: int = Field(description="Largest PDF the parser reads.")
    pdf_timeout_s: float = Field(description="Longest the PDF parser may run (seconds).")
    max_pasted_chars: int = Field(description="Longest pasted CV or JD text accepted by a tool.")
    max_input_chars: int = Field(description="Document text kept after sanitising (characters).")
    max_page_chars: int = Field(
        description="Web page text kept for the Research agent (characters)."
    )
    search_timeout_s: float = Field(
        description="Longest one web search request may take (seconds)."
    )
    search_max_results: int = Field(description="Results kept from one web search.")
    search_result_chars: int = Field(description="Text kept from each web search result.")
    max_suggestions: int = Field(description="Most next-step buttons under one advisor reply.")
    suggestion_label_chars: int = Field(description="Longest label of a next-step button.")
    suggestion_query_chars: int = Field(description="Longest message a next-step button sends.")
    max_state_files: int = Field(description="Most file names in one new chat's state.")
    max_message_chars: int = Field(description="Longest chat message.")
    approval_ttl_s: float = Field(description="How long an approval request stays valid (seconds).")
    max_notes: int = Field(description="Most long-term notes one user may keep.")
    note_max_chars: int = Field(description="Longest long-term note (and its quote).")
    quote_min_chars: int = Field(description="Shortest quote of the user's words a note needs.")
    recall_query_max_chars: int = Field(description="Longest recall query.")
    log_max_chats: int = Field(description="Chats listed on the Logs page.")
    log_max_calls_per_chat: int = Field(description="Tool calls read for one chat's log.")
    audit_arg_max_chars: int = Field(
        description="Audit log keeps a string argument up to this long; longer ones as a fingerprint."
    )
    smtp_timeout_s: float = Field(description="SMTP connection timeout (seconds).")
    qdrant_timeout_s: float = Field(description="Qdrant request timeout (seconds).")
    import_probe_timeout_s: float = Field(
        description="Time allowed for the child-process check that qdrant/fastembed load (seconds)."
    )
    readiness_timeout_s: float = Field(
        description="How long the launcher waits for the backend to report ready (seconds)."
    )
    frontend_request_timeout_s: int = Field(
        gt=0,
        description="Longest the Next.js server waits for one backend call (seconds); a chat turn "
        "is one call, so keep it above turn_timeout_s.",
    )
    empty_turn_retries: int = Field(
        ge=0,
        description="How many more times a chat message is run when the model answered it with "
        "nothing but an error (for example a content-filter block) and no tool had run.",
    )


PROVIDER_OF: dict[ModelKey, Provider] = {
    "gemini_model": "gemini",
    "openrouter_model": "openrouter",
    "local_model": "ollama",
}


class Models(BaseModel):
    """Which of the three models each role runs: `gemini_model`, `openrouter_model` or
    `local_model` (the names of the settings above). Written out in settings.json; no defaults.
    One run can change a role from the environment: `MODELS__SCORING=local_model`.
    """

    model_config = ConfigDict(extra="forbid")

    advisor: ModelKey = Field(description="The chat agent that talks to the user.")
    research: ModelKey = Field(description="The Research agent (company facts from the web).")
    apply: ModelKey = Field(description="The Application agent (drafts the email for approval).")
    scoring: ModelKey = Field(
        description="The scoring workflow (reads the CV and each JD, scores the fit) and the evals."
    )
    search: ModelKey = Field(
        description="Google search sub-agent; must be gemini_model; used only when "
        "google_search_enabled is true."
    )

    @field_validator("search")
    @classmethod
    def _search_is_gemini(cls, value: str) -> str:
        if value != "gemini_model":
            raise ValueError("Google search runs on Gemini: use gemini_model")
        return value


class RateLimitSetting(BaseModel):
    """`calls` per `per_seconds`, per user and agent (harness step 4)."""

    model_config = ConfigDict(extra="forbid")

    calls: int = Field(gt=0)
    per_seconds: float = Field(gt=0)


class GuardedJsonSource(JsonConfigSettingsSource):
    """The settings file, minus the chance of committing a secret in it."""

    def __init__(self, settings_cls):
        super().__init__(settings_cls)
        misplaced = sorted(ENV_ONLY & set(self.json_data))
        if misplaced:
            raise ValueError(
                f"{self.json_file_path}: {', '.join(misplaced)} belongs in .env (it differs per "
                "machine), not in settings.json."
            )
        bad = sorted(_secret_keys(self.json_data))
        if bad:
            raise ValueError(
                f"{self.json_file_path}: {', '.join(bad)} look like secrets. Put secrets in .env "
                "(or the environment), never in settings.json."
            )


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=ENV_FILE,
        env_file_encoding="utf-8",
        json_file=SETTINGS_FILE,
        json_file_encoding="utf-8",
        env_nested_delimiter="__",
        extra="ignore",
    )

    @classmethod
    def settings_customise_sources(
        cls,
        settings_cls: type[BaseSettings],
        init_settings: PydanticBaseSettingsSource,
        env_settings: PydanticBaseSettingsSource,
        dotenv_settings: PydanticBaseSettingsSource,
        file_secret_settings: PydanticBaseSettingsSource,
    ) -> tuple[PydanticBaseSettingsSource, ...]:
        return (init_settings, env_settings, dotenv_settings, GuardedJsonSource(settings_cls))

    # ---- Model provider: one switch; the harness never depends on it ---------------------------
    gemini_model: str = Field(description="Gemini model name (native).")
    openrouter_model: str = Field(
        description="OpenRouter model in LiteLLM form: openrouter/<slug>."
    )
    local_model: str = Field(
        description="Local Ollama model as `ollama list` shows it, e.g. gemma4:12b."
    )
    models: Models = Field(
        description="Which of gemini_model, openrouter_model or local_model each role runs."
    )
    ollama_base_url: str = Field(
        description="Address of the Ollama server (no key needed), e.g. http://localhost:11434."
    )
    openrouter_reasoning_effort: ReasoningEffort = Field(
        description="How hard an OpenRouter reasoning model thinks: default (send nothing), off, "
        "minimal, low, medium, high or xhigh. More effort costs more tokens and time. Some models "
        "(DeepSeek Flash) break structured output with reasoning on: use off for them."
    )
    openrouter_reasoning_hide: bool = Field(
        description="Ask OpenRouter to leave the reasoning text out of the reply (the model still "
        "reasons and the tokens are still billed). Ignored when the effort is off."
    )
    google_search_enabled: bool = Field(
        description="Run Google search (a Gemini sub-agent, token-heavy) next to Tavily in company "
        "research. False: research uses Tavily only and the researcher is not required to call Google."
    )

    # ---- Secrets: .env or the environment only (never settings.json); None = not set ------------
    # GEMINI_API_KEY is the name to use; GOOGLE_API_KEY is accepted too (the SDK's own name)
    gemini_api_key: SecretStr | None = Field(
        default=None, validation_alias=AliasChoices("GEMINI_API_KEY", "GOOGLE_API_KEY")
    )
    openrouter_api_key: SecretStr | None = None
    search_api_key: SecretStr | None = None
    # Key of the Qdrant server (QDRANT__SERVICE__API_KEY in src/deployment/compose.public.yaml, used when
    # its dashboard is reachable from outside). None = Qdrant is open on this machine.
    qdrant_api_key: SecretStr | None = None
    # Who the launcher and the live eval act as, and that user's key. Both from .env (the key is
    # handed to the Streamlit app by the launcher, which cannot read .env itself).
    user_id: str | None = Field(
        default=None, description="The user this machine acts as (.env only)."
    )
    user_api_key: SecretStr | None = None

    # ---- Who and where ----------------------------------------------------------------------
    users_file: Path = Field(
        description="Users file (hashed API keys, scopes); create users with scripts/add_user.py."
    )
    web_users_file: Path = Field(
        description="Sign-in users of the Next.js frontend (password hash and API key each); create "
        "them with scripts/add_user.py --web-login. When the file exists the frontend asks for a "
        "login, otherwise it acts as the single USER_ID."
    )
    backend_url: str = Field(description="Where the frontend finds the backend.")
    frontend: Frontend = Field(
        description="Which frontend scripts/deploy.py starts: streamlit (src/frontend) or next "
        "(src/frontend-js, built first with npm run build). `--frontend` overrides it for one run."
    )
    streamlit_port: int = Field(gt=0, lt=65536, description="Port of the Streamlit frontend.")
    next_port: int = Field(
        gt=0, lt=65536, description="Port of the Next.js frontend (3000 is Grafana's)."
    )
    app_db: str = Field(description="SQLite file: audit log, approvals, work store.")
    session_db: str = Field(
        description="Chat history lives in its own file so ADK's session schema never touches app_db."
    )
    artifacts_dir: Path = Field(
        description="Uploaded CV and JD files, kept by ADK's artifact service (services/artifacts.py)."
    )

    # ---- Outgoing mail -----------------------------------------------------------------------
    smtp_host: str = Field(
        description="With a host (a mail catcher such as Mailpit on localhost:1025) the message is "
        "sent there; empty writes an .eml file under data/outbox."
    )
    smtp_port: int = Field(description="SMTP port of smtp_host.")
    mail_from: str = Field(description="Sender address of application emails.")

    # ---- Limits ------------------------------------------------------------------------------
    max_cost_per_request_usd: float | None = Field(
        description="Cost cap per request; null = no cap."
    )
    max_llm_calls_per_turn: int = Field(
        description="Most model calls one chat turn may make (ADK's own default is 500)."
    )
    turn_timeout_s: float = Field(
        description="Longest a whole chat turn may run (seconds); a stuck model ends the turn with an "
        "error instead of leaving the chat silent."
    )

    # ---- Limits and rate limits (every number that shapes behaviour) -------------------------
    limits: Limits = Field(description="Caps, timeouts and sizes (group).")
    rate_limits: dict[str, RateLimitSetting] = Field(
        description="Per tool: calls allowed per time window, per user and agent (harness step 4)."
    )

    # ---- Observability and memory -------------------------------------------------------------
    otlp_endpoint: str = Field(
        description="Where to send traces (OTLP over HTTP, e.g. http://localhost:4318 for Tempo); "
        "empty = tracing off."
    )
    qdrant_url: str = Field(
        description="Qdrant for long-term memory (src/deployment/compose.yaml); empty = the feature is off."
    )
    embed_model: str = Field(
        description="Local fastembed model for long-term memory (downloads on first use; about "
        "130 MB for the default). Larger: BAAI/bge-large-en-v1.5; other languages: "
        "intfloat/multilingual-e5-large."
    )
    llm_price_in_per_mtok: float = Field(
        description="USD per million input tokens, for a model LiteLLM has no price for (0 = LiteLLM)."
    )
    llm_price_out_per_mtok: float = Field(
        description="USD per million output tokens, for a model LiteLLM has no price for (0 = LiteLLM)."
    )

    @field_validator("users_file", "web_users_file", "artifacts_dir", mode="after")
    @classmethod
    def _path_from_root(cls, value: Path) -> Path:
        return value if value.is_absolute() else ROOT / value

    @field_validator("app_db", "session_db", mode="after")
    @classmethod
    def _db_from_root(cls, value: str) -> str:
        if value == ":memory:" or Path(value).is_absolute():
            return value
        return str(ROOT / value)

    def spec(self, role: Role = "scoring") -> tuple[Provider, str]:
        """`(provider, model name)` of a role."""
        key: ModelKey = getattr(self.models, role)
        return PROVIDER_OF[key], getattr(self, key)

    def model_name(self, role: Role = "scoring") -> str:
        return self.spec(role)[1]

    def provider_of(self, role: Role = "scoring") -> Provider:
        return self.spec(role)[0]

    @property
    def active_model(self) -> str:
        """The scoring model: what the evals measure and name their result files after."""
        return self.model_name("scoring")

    def model_for_agent(self, agent_name: str) -> str:
        """The model a harness identity runs on (metrics label)."""
        role: Role = {
            "advisor": "advisor",
            "researcher": "research",
            "job_application": "apply",
        }.get(agent_name, "scoring")
        return self.model_name(role)

    def roles_by_provider(self) -> dict[Provider, list[Role]]:
        """Which roles use each provider. The search role counts only when Google search is on."""
        used: dict[Provider, list[Role]] = {}
        for role in get_args(Role):
            if role == "search" and not self.google_search_enabled:
                continue
            used.setdefault(self.provider_of(role), []).append(role)
        return used

    def models_in_use(self) -> list[Role]:
        """The roles that run (all but `search` while Google search is off)."""
        return [r for rs in self.roles_by_provider().values() for r in rs]

    def provider_key(self, provider: Provider) -> SecretStr | None:
        """The provider's key; None for Ollama, which has none (see `needs_key`)."""
        if provider == "ollama":
            return None
        return self.gemini_api_key if provider == "gemini" else self.openrouter_api_key

    def needs_key(self, provider: Provider) -> bool:
        return provider != "ollama"

    def key_env_name(self, provider: Provider) -> str:
        return {"gemini": "GEMINI_API_KEY", "openrouter": "OPENROUTER_API_KEY", "ollama": ""}[
            provider
        ]

    def build_llm(self, role: Role = "scoring"):
        """Value for `LlmAgent(model=...)` for a role."""
        provider, name = self.spec(role)
        return self.llm_from(provider, name)

    def llm_from(self, provider: Provider, name: str):
        """A plain name for native Gemini, `LiteLlm` for the others."""
        self.export_provider_env()
        if provider == "gemini":
            return name
        from google.adk.models.lite_llm import LiteLlm

        if provider == "ollama":  # a local server: no key, no reasoning option
            return LiteLlm(model=f"ollama_chat/{name}", api_base=self.ollama_base_url)
        reasoning = self.openrouter_reasoning_request()
        extra = {"extra_body": {"reasoning": reasoning}} if reasoning else {}
        return LiteLlm(model=name, **extra)

    def openrouter_reasoning_request(self) -> dict:
        """The `reasoning` object sent with each OpenRouter request ({} sends nothing)."""
        effort = self.openrouter_reasoning_effort
        if effort == "off":
            return {"enabled": False}
        body: dict = {} if effort == "default" else {"effort": effort}
        if self.openrouter_reasoning_hide:
            body["exclude"] = True
        return body

    def export_provider_env(self) -> None:
        """Copy provider keys into os.environ, which ADK and LiteLLM read directly.

        The Google SDK reads GEMINI_API_KEY; exporting both names makes it warn, so only one.
        Does not overwrite variables that are already set.
        """
        if self.gemini_api_key is not None:
            os.environ.setdefault("GEMINI_API_KEY", self.gemini_api_key.get_secret_value())
        if self.openrouter_api_key is not None:
            os.environ.setdefault("OPENROUTER_API_KEY", self.openrouter_api_key.get_secret_value())


def load_settings() -> Settings:
    """`Settings()`, with one readable message when a setting is missing."""
    try:
        return Settings()
    except ValidationError as e:
        missing = [str(err["loc"][0]) for err in e.errors() if err["type"] == "missing"]
        if not missing:
            raise
        raise RuntimeError(
            f"Missing settings: {', '.join(missing)}. Add them to {SETTINGS_FILE} "
            "(or set them in .env or the environment): there are no defaults in code."
        ) from None


settings = load_settings()


def _flat(
    cls: type[Settings], current: Settings | None
) -> list[tuple[str, object, str, bool, list[str]]]:
    """(dotted name, value, description, is_secret, env names) for every setting, groups expanded."""
    rows = []
    for name, field in cls.model_fields.items():
        alias = field.validation_alias
        envs = [n.upper() for n in (alias.choices if isinstance(alias, AliasChoices) else [name])]
        value = getattr(current, name, None) if current is not None else None
        secret = "SecretStr" in str(field.annotation)
        if isinstance(value, Limits):
            for sub, subfield in Limits.model_fields.items():
                rows.append(
                    (
                        f"{name}.{sub}",
                        getattr(value, sub),
                        subfield.description or "",
                        False,
                        [f"{name}__{sub}".upper()],
                    )
                )
        elif isinstance(value, dict):
            for key, item in value.items():
                rows.append(
                    (
                        f"{name}.{key}",
                        f"{item.calls} per {item.per_seconds:g} s",
                        field.description or "",
                        False,
                        [f"{name}__{key}".upper()],
                    )
                )
        else:
            rows.append((name, value, field.description or "", secret, envs))
    return rows


def sources_of(cls: type[Settings] = Settings, current: Settings | None = None) -> dict[str, str]:
    """Where each setting's value comes from: environment, .env, settings.json or (a secret) unset."""
    from dotenv import dotenv_values

    current = current or settings
    in_dotenv = {k.upper() for k in dotenv_values(cls.model_config["env_file"])}
    in_env = {k.upper() for k in os.environ}
    in_json = GuardedJsonSource(cls).json_data
    where = {}
    for dotted, _value, _desc, _secret, envs in _flat(cls, current):
        top, _, sub = dotted.partition(".")
        env_hit = set(envs) & in_env
        if not env_hit and sub:  # a whole group given as one JSON value, e.g. LIMITS={...}
            env_hit = {top.upper()} & in_env
        if env_hit:
            where[dotted] = "environment"
        elif set(envs) & in_dotenv or (sub and top.upper() in in_dotenv):
            where[dotted] = ".env"
        elif (top in in_json) and (not sub or sub in (in_json[top] or {})):
            where[dotted] = "settings.json"
        else:
            where[dotted] = "not set"
    return where


def describe(current: Settings | None = None) -> str:
    """Every setting: value (secrets only as set/not set), source, and what it is for."""
    current = current or settings
    where = sources_of(Settings, current)
    lines = []
    for dotted, value, description, secret, _envs in _flat(Settings, current):
        shown = ("set" if value else "not set") if secret else value
        lines.append(f"{dotted:34} {str(shown)!r:40} [{where[dotted]}]")
        if description:
            lines.append(f"    {description}")
    return "\n".join(lines)


if __name__ == "__main__":
    print(describe())
