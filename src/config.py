"""Central settings. `settings.json` (repo root, committed) is the source of truth for every value
that is not a secret; there is no default in this file. `.env` holds only secrets.

Precedence, highest first: real environment variable > `.env` > `settings.json`.
A setting missing from all three stops the program at start-up and says which. A secret-looking key
in `settings.json` is refused (a key must never be committed). Secrets are `SecretStr`, so printing
or logging a Settings object never shows them. Paths live in `src/paths.py`.

    from src.config import settings
    settings.llm_provider                   # "gemini" | "openrouter" (switch in settings.json)
    settings.active_model                   # model name for the selected provider
    settings.build_llm()                    # what to pass as LlmAgent(model=...)

    uv run python -m src.config             # every setting, its value and where it came from
"""

import os
import re
from pathlib import Path
from typing import Literal

from pydantic import AliasChoices, Field, SecretStr, ValidationError, field_validator
from pydantic_settings import (
    BaseSettings,
    JsonConfigSettingsSource,
    PydanticBaseSettingsSource,
    SettingsConfigDict,
)

from src.paths import ENV_FILE, ROOT, SETTINGS_FILE

Provider = Literal["gemini", "openrouter"]
SECRET_KEY = re.compile(r"key|secret|password|token", re.IGNORECASE)


class GuardedJsonSource(JsonConfigSettingsSource):
    """The settings file, minus the chance of committing a secret in it."""

    def __init__(self, settings_cls):
        super().__init__(settings_cls)
        bad = sorted(k for k in self.json_data if SECRET_KEY.search(k))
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
    llm_provider: Provider = Field(description="Model provider: gemini or openrouter.")
    gemini_model: str = Field(description="Gemini model name (native).")
    openrouter_model: str = Field(
        description="OpenRouter model in LiteLLM form: openrouter/<slug>."
    )
    openrouter_reasoning: bool = Field(
        description="Reasoning models leak their reasoning into the reply and break structured "
        "output (DeepSeek Flash: 0/3 valid JSON with reasoning on, 3/3 off). Keep false unless needed."
    )

    # ---- Secrets: .env or the environment only (never settings.json); None = not set ------------
    # GEMINI_API_KEY is the name to use; GOOGLE_API_KEY is accepted too (the SDK's own name)
    gemini_api_key: SecretStr | None = Field(
        default=None, validation_alias=AliasChoices("GEMINI_API_KEY", "GOOGLE_API_KEY")
    )
    openrouter_api_key: SecretStr | None = None
    search_api_key: SecretStr | None = None
    # The key of `user_id`, handed to the Streamlit app by the launcher (it cannot read .env).
    user_api_key: SecretStr | None = None

    # ---- Who and where ----------------------------------------------------------------------
    users_file: Path = Field(
        description="Users file (hashed API keys, scopes); create users with scripts/add_user.py."
    )
    user_id: str = Field(description="The user the launcher hands to the Streamlit app.")
    backend_url: str = Field(description="Where the frontend finds the backend.")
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

    # ---- Observability and memory -------------------------------------------------------------
    otlp_endpoint: str = Field(
        description="Where to send traces (OTLP over HTTP, e.g. http://localhost:4318 for Tempo); "
        "empty = tracing off."
    )
    qdrant_url: str = Field(
        description="Qdrant for long-term memory (src/ops/compose.yaml); empty = the feature is off."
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

    @field_validator("users_file", "artifacts_dir", mode="after")
    @classmethod
    def _path_from_root(cls, value: Path) -> Path:
        return value if value.is_absolute() else ROOT / value

    @field_validator("app_db", "session_db", mode="after")
    @classmethod
    def _db_from_root(cls, value: str) -> str:
        if value == ":memory:" or Path(value).is_absolute():
            return value
        return str(ROOT / value)

    def model_name(self, provider: Provider | None = None) -> str:
        return (
            self.gemini_model
            if (provider or self.llm_provider) == "gemini"
            else self.openrouter_model
        )

    def provider_key(self, provider: Provider | None = None) -> SecretStr | None:
        gemini = (provider or self.llm_provider) == "gemini"
        return self.gemini_api_key if gemini else self.openrouter_api_key

    def key_env_name(self, provider: Provider | None = None) -> str:
        return (
            "GEMINI_API_KEY"
            if (provider or self.llm_provider) == "gemini"
            else "OPENROUTER_API_KEY"
        )

    @property
    def active_model(self) -> str:
        return self.model_name()

    def build_llm(self, provider: Provider | None = None):
        """Value for `LlmAgent(model=...)`: a plain name for native Gemini, LiteLlm otherwise."""
        provider = provider or self.llm_provider
        self.export_provider_env()
        if provider == "gemini":
            return self.gemini_model
        from google.adk.models.lite_llm import LiteLlm

        extra = (
            {} if self.openrouter_reasoning else {"extra_body": {"reasoning": {"enabled": False}}}
        )
        return LiteLlm(model=self.openrouter_model, **extra)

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


def sources_of(cls: type[Settings] = Settings) -> dict[str, str]:
    """Where each setting's value comes from: environment, .env, settings.json or (a secret) unset."""
    from dotenv import dotenv_values

    in_dotenv = {k.upper() for k in dotenv_values(cls.model_config["env_file"])}
    where = {}
    for name, field in cls.model_fields.items():
        alias = field.validation_alias
        names = {n.upper() for n in (alias.choices if isinstance(alias, AliasChoices) else [name])}
        if names & {k.upper() for k in os.environ}:
            where[name] = "environment"
        elif names & in_dotenv:
            where[name] = ".env"
        elif name in GuardedJsonSource(cls).json_data:
            where[name] = "settings.json"
        else:
            where[name] = "not set"
    return where


def describe(current: Settings | None = None) -> str:
    """Every setting: value (secrets only as set/not set), source, and what it is for."""
    current = current or settings
    where = sources_of()
    lines = []
    for name, field in Settings.model_fields.items():
        value = getattr(current, name)
        is_secret = "SecretStr" in str(field.annotation)
        shown = ("set" if value else "not set") if is_secret else value
        lines.append(f"{name:26} {str(shown)!r:48} [{where[name]}]")
        if field.description:
            lines.append(f"    {field.description}")
    return "\n".join(lines)


if __name__ == "__main__":
    print(describe())
