"""Central settings. Defaults live here; values in `.env` (or real environment variables) override.

Precedence, highest first: real environment variable > `.env` > default below.
Secrets are `SecretStr`, so printing or logging a Settings object never shows them.
Paths live in `src/paths.py`.

    from src.config import settings
    settings.llm_provider                   # "gemini" | "openrouter" (switch in .env)
    settings.active_model                   # model name for the selected provider
    settings.build_llm()                    # what to pass as LlmAgent(model=...)
"""

import os
from pathlib import Path
from typing import Literal

from pydantic import AliasChoices, Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

from src.paths import ARTIFACTS_DIR, ENV_FILE, SESSIONS_DB, USERS_FILE

Provider = Literal["gemini", "openrouter"]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=ENV_FILE, env_file_encoding="utf-8", extra="ignore")

    # One switch for the model provider; the harness never depends on it.
    llm_provider: Provider = "gemini"
    gemini_model: str = "gemini-3.5-flash"
    openrouter_model: str = "openrouter/~deepseek/deepseek-flash-latest"  # LiteLLM form
    # Reasoning models leak their reasoning into the reply, which breaks structured output
    # (DeepSeek Flash: 0/3 valid JSON with reasoning on, 3/3 off). Keep off unless needed.
    openrouter_reasoning: bool = False

    # Secrets (never commit; set in .env)
    # GEMINI_API_KEY is the name to use; GOOGLE_API_KEY is accepted too (the SDK's own name)
    gemini_api_key: SecretStr | None = Field(
        default=None, validation_alias=AliasChoices("GEMINI_API_KEY", "GOOGLE_API_KEY")
    )
    openrouter_api_key: SecretStr | None = None
    search_api_key: SecretStr | None = None

    # Who may call the backend lives in a users file (hashed keys; create with scripts/add_user.py).
    users_file: Path = USERS_FILE
    # What the launcher hands to the Streamlit app, which cannot read .env itself.
    user_id: str = "demo-user"
    api_key: SecretStr | None = None

    # Services
    backend_url: str = "http://127.0.0.1:8000"
    app_db: str = "app.db"
    # Chat history lives in its own file so ADK's session schema never touches app.db.
    session_db: str = str(SESSIONS_DB)
    # Uploaded CV and JD files are kept here by ADK's artifact service (see services/artifacts.py).
    artifacts_dir: Path = ARTIFACTS_DIR
    # Outgoing mail: with SMTP_HOST set (a mail catcher such as Mailpit on localhost:1025) the
    # message is sent there; with it empty it is written as an .eml file under data/outbox.
    smtp_host: str = ""
    smtp_port: int = 1025
    mail_from: str = "advisor@jobfit.test"

    # Budget
    max_cost_per_request_usd: float | None = None  # None = no cap
    # Most model calls one chat turn may make (ADK's own default is 500); the run stops past it.
    max_llm_calls_per_turn: int = 30
    # Longest a whole chat turn may run, in seconds. A model that never answers ends the turn with
    # an error instead of leaving the chat silent.
    turn_timeout_s: float = 240
    # Where to send traces (OTLP over HTTP, e.g. http://localhost:4318 for Tempo). Empty = tracing off.
    otlp_endpoint: str = ""
    # Long-term memory: notes the Advisor saves about the user, in Qdrant (src/ops/compose.yaml).
    # Empty QDRANT_URL turns the feature off. Embeddings are computed locally (fastembed): the model
    # downloads on first use (about 1.2 GB for the default).
    qdrant_url: str = "http://localhost:6333"
    embed_model: str = "BAAI/bge-large-en-v1.5"
    # USD per million tokens, for a model LiteLLM has no price for (0 = use LiteLLM's table)
    llm_price_in_per_mtok: float = 0.0
    llm_price_out_per_mtok: float = 0.0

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


settings = Settings()
