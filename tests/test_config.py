import os

import pytest

from src.config import Settings


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    for name in (
        "LLM_PROVIDER",
        "GEMINI_MODEL",
        "OPENROUTER_MODEL",
        "GEMINI_API_KEY",
        "GOOGLE_API_KEY",
        "OPENROUTER_API_KEY",
        "MAX_COST_PER_REQUEST_USD",
    ):
        monkeypatch.delenv(name, raising=False)


def _settings(tmp_path, env_text: str = "") -> Settings:
    f = tmp_path / ".env"
    f.write_text(env_text, encoding="utf-8")
    return Settings(_env_file=f)


def test_defaults_when_env_file_empty(tmp_path):
    s = _settings(tmp_path)
    assert s.llm_provider == "gemini"
    assert s.active_model == Settings.model_fields["gemini_model"].default
    assert s.gemini_api_key is None
    assert s.max_cost_per_request_usd is None


def test_env_file_overrides_default(tmp_path):
    s = _settings(tmp_path, "GEMINI_MODEL=my-model\nMAX_COST_PER_REQUEST_USD=0.05\n")
    assert s.active_model == "my-model"
    assert s.max_cost_per_request_usd == 0.05


def test_real_env_beats_env_file(tmp_path, monkeypatch):
    monkeypatch.setenv("GEMINI_MODEL", "from-os-env")
    assert _settings(tmp_path, "GEMINI_MODEL=from-file\n").active_model == "from-os-env"


def test_provider_switch_selects_model_and_key(tmp_path):
    s = _settings(tmp_path, "LLM_PROVIDER=openrouter\nOPENROUTER_API_KEY=or-key\n")
    assert s.llm_provider == "openrouter"
    assert s.active_model.startswith("openrouter/")
    assert s.key_env_name() == "OPENROUTER_API_KEY"
    assert s.provider_key().get_secret_value() == "or-key"
    # the other provider stays reachable explicitly (used by the two-model comparison)
    assert s.model_name("gemini") == s.gemini_model
    assert s.provider_key("gemini") is None


def test_invalid_provider_rejected(tmp_path):
    with pytest.raises(ValueError):
        _settings(tmp_path, "LLM_PROVIDER=openai\n")


def test_build_llm_gemini_is_plain_name_and_openrouter_is_litellm(tmp_path):
    from google.adk.models.lite_llm import LiteLlm

    s = _settings(tmp_path)
    assert s.build_llm("gemini") == s.gemini_model
    llm = s.build_llm("openrouter")
    assert isinstance(llm, LiteLlm) and llm.model == s.openrouter_model
    # reasoning is disabled by default so replies stay clean JSON
    assert llm._additional_args["extra_body"] == {"reasoning": {"enabled": False}}
    on = _settings(tmp_path, "OPENROUTER_REASONING=true\n").build_llm("openrouter")
    assert "extra_body" not in on._additional_args


def test_unknown_keys_ignored_and_secrets_not_printed(tmp_path):
    s = _settings(tmp_path, "GEMINI_API_KEY=sekret123\nSOMETHING_ELSE=1\n")
    assert "sekret123" not in repr(s) and "sekret123" not in str(s)
    assert s.gemini_api_key.get_secret_value() == "sekret123"


def test_gemini_key_accepts_google_api_key_alias(tmp_path):
    s = _settings(tmp_path, "GOOGLE_API_KEY=alias-key\n")
    assert s.provider_key("gemini").get_secret_value() == "alias-key"
    assert s.key_env_name("gemini") == "GEMINI_API_KEY"


def test_export_provider_env_does_not_overwrite(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "already-set")
    _settings(tmp_path, "GEMINI_API_KEY=g\nOPENROUTER_API_KEY=o\n").export_provider_env()
    assert os.environ["GEMINI_API_KEY"] == "g"
    assert "GOOGLE_API_KEY" not in os.environ
    assert os.environ["OPENROUTER_API_KEY"] == "already-set"
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("GOOGLE_API_KEY", raising=False)
