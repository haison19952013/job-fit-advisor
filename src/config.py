"""Central settings. Defaults live here; values in `.env` (or real environment variables) override.

Precedence, highest first: real environment variable > `.env` > default below.
Secrets are `SecretStr`, so printing or logging a Settings object never shows them.
Paths live in `dir.py`.

    from src.config import settings
    settings.model                          # str
    settings.google_api_key                 # SecretStr | None  (use .get_secret_value())
"""

import os

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

from src.paths import ENV_FILE


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=ENV_FILE, env_file_encoding="utf-8", extra="ignore")

    # Models (A = primary, B = second model for the comparison; both via the same harness)
    model: str = "gemini-3.5-flash"
    second_model: str = "openrouter/~deepseek/deepseek-flash-latest"  # LiteLLM via OpenRouter

    # Provider and tool secrets (never commit; set in .env)
    google_api_key: SecretStr | None = None
    anthropic_api_key: SecretStr | None = None
    openrouter_api_key: SecretStr | None = None
    search_api_key: SecretStr | None = None

    # Services
    backend_url: str = "http://127.0.0.1:8000"
    app_db: str = "app.db"

    # Budget
    max_cost_per_request_usd: float | None = None  # None = no cap

    def export_provider_env(self) -> None:
        """Copy provider keys into os.environ, which ADK and LiteLLM read directly.

        Does not overwrite variables that are already set.
        """
        for name in ("google_api_key", "anthropic_api_key", "openrouter_api_key"):
            value = getattr(self, name)
            if value is not None:
                os.environ.setdefault(name.upper(), value.get_secret_value())


settings = Settings()
