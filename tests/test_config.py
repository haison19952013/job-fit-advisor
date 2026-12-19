"""Settings: settings.json is the source of truth (no defaults in code), .env holds secrets, a real
environment variable beats both."""

import json
import os

import pytest
from pydantic import SecretStr
from pydantic_settings import SettingsConfigDict

from src import config
from src.config import Settings, describe, sources_of
from src.paths import ROOT, SETTINGS_FILE

COMMITTED = json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    """The test run itself sets some variables (temp databases); none may leak into these tests."""
    for name in Settings.model_fields:
        monkeypatch.delenv(name.upper(), raising=False)
    monkeypatch.delenv("GOOGLE_API_KEY", raising=False)


def _class(tmp_path, env_text: str = "", file_json: dict | None = None) -> type[Settings]:
    """Settings reading a temporary `.env` and a temporary settings file (the committed one by default)."""
    env, file = tmp_path / ".env", tmp_path / "settings.json"
    env.write_text(env_text, encoding="utf-8")
    file.write_text(json.dumps(COMMITTED if file_json is None else file_json), encoding="utf-8")

    class Temp(Settings):
        model_config = SettingsConfigDict(
            **{**Settings.model_config, "env_file": env, "json_file": file}
        )

    return Temp


def _settings(tmp_path, env_text: str = "", file_json: dict | None = None) -> Settings:
    return _class(tmp_path, env_text, file_json)()


def test_values_come_from_settings_json_when_nothing_overrides(tmp_path):
    s = _settings(
        tmp_path, file_json={**COMMITTED, "openrouter_model": "from-json", "turn_timeout_s": 9}
    )
    assert s.active_model == "from-json" and s.turn_timeout_s == 9
    assert s.max_cost_per_request_usd is None  # null in the file: no cap
    assert s.gemini_api_key is None and s.user_api_key is None  # secrets are not in the file


def test_relative_paths_are_resolved_against_the_repo_root(tmp_path):
    s = _settings(tmp_path)
    assert s.users_file == ROOT / "data" / "users.json"
    assert s.artifacts_dir == ROOT / "data" / "artifacts"
    assert s.session_db == str(ROOT / "data" / "sessions.db")
    assert _settings(tmp_path, file_json={**COMMITTED, "app_db": ":memory:"}).app_db == ":memory:"


def test_env_file_overrides_settings_json(tmp_path):
    s = _settings(tmp_path, "OPENROUTER_MODEL=my-model\nMAX_COST_PER_REQUEST_USD=0.05\n")
    assert s.active_model == "my-model"
    assert s.max_cost_per_request_usd == 0.05


def test_real_env_beats_env_file_and_settings_json(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENROUTER_MODEL", "from-os-env")
    s = _settings(
        tmp_path, "OPENROUTER_MODEL=from-file\n", {**COMMITTED, "openrouter_model": "from-json"}
    )
    assert s.active_model == "from-os-env"


def test_there_is_no_default_in_code_a_missing_setting_fails_and_is_named(tmp_path, monkeypatch):
    partial = {k: v for k, v in COMMITTED.items() if k not in ("local_model", "turn_timeout_s")}
    monkeypatch.setattr(config, "Settings", _class(tmp_path, file_json=partial))
    with pytest.raises(RuntimeError, match=r"Missing settings: local_model, turn_timeout_s"):
        config.load_settings()


def test_a_missing_setting_can_still_come_from_the_environment(tmp_path, monkeypatch):
    partial = {k: v for k, v in COMMITTED.items() if k != "turn_timeout_s"}
    monkeypatch.setenv("TURN_TIMEOUT_S", "5")
    assert _settings(tmp_path, file_json=partial).turn_timeout_s == 5


@pytest.mark.parametrize(
    "key", ["openrouter_api_key", "user_api_key", "my_secret", "db_password", "auth_token"]
)
def test_a_secret_in_settings_json_is_refused(tmp_path, key):
    with pytest.raises(ValueError, match="look like secrets"):
        _settings(tmp_path, file_json={**COMMITTED, key: "sk-oops"})


def test_secrets_come_from_env_and_are_never_printed(tmp_path):
    s = _settings(tmp_path, "GEMINI_API_KEY=sekret123\nUSER_API_KEY=k-456\nSOMETHING_ELSE=1\n")
    assert "sekret123" not in repr(s) and "sekret123" not in str(s)
    assert s.gemini_api_key.get_secret_value() == "sekret123"
    assert s.user_api_key.get_secret_value() == "k-456"


def test_each_role_picks_one_of_the_three_models_and_its_key(tmp_path):
    s = _settings(
        tmp_path,
        "OPENROUTER_API_KEY=or-key\nMODELS__ADVISOR=local_model\nMODELS__SCORING=gemini_model\n",
    )
    assert s.provider_of("advisor") == "ollama" and s.model_name("advisor") == s.local_model
    assert s.provider_of("scoring") == "gemini" and s.active_model == s.gemini_model
    assert s.provider_of("research") == "openrouter"  # the committed default
    assert s.key_env_name("openrouter") == "OPENROUTER_API_KEY"
    assert s.provider_key("openrouter").get_secret_value() == "or-key"
    assert s.provider_key("gemini") is None
    assert s.model_for_agent("advisor") == s.local_model
    assert s.model_for_agent("analyst_scoring") == s.gemini_model  # the scoring workflow
    assert s.model_for_agent("researcher") == s.openrouter_model


def test_a_role_must_name_one_of_the_three_models(tmp_path):
    with pytest.raises(ValueError):
        _settings(tmp_path, "MODELS__ADVISOR=gpt-9\n")


def test_only_roles_that_run_count_for_the_providers_in_use(tmp_path):
    off = _settings(tmp_path, "GOOGLE_SEARCH_ENABLED=false\n")
    assert "gemini" not in off.roles_by_provider()  # Google search is idle
    on = _settings(tmp_path, "GOOGLE_SEARCH_ENABLED=true\n")
    assert on.roles_by_provider()["gemini"] == ["google_search"]  # always gemini_model
    assert on.model_name("google_search") == on.gemini_model


def test_build_llm_gemini_is_plain_name_and_openrouter_is_litellm(tmp_path):
    from google.adk.models.lite_llm import LiteLlm

    s = _settings(
        tmp_path,
        "MODELS__RESEARCH=gemini_model\n",
        {**COMMITTED, "openrouter_reasoning_effort": "off"},
    )
    assert s.build_llm("research") == s.gemini_model  # a plain name for native Gemini
    llm = s.build_llm("advisor")
    assert isinstance(llm, LiteLlm) and llm.model == s.openrouter_model
    # with reasoning off, the request says so, so replies stay clean JSON
    assert llm._additional_args["extra_body"] == {"reasoning": {"enabled": False}}
    on = _settings(
        tmp_path,
        "OPENROUTER_REASONING_EFFORT=default\n",
        {**COMMITTED, "openrouter_reasoning_effort": "off", "openrouter_reasoning_hide": False},
    )
    assert "extra_body" not in on.build_llm("advisor")._additional_args  # the model's own default


@pytest.mark.parametrize(
    "effort, hide, sent",
    [
        ("default", False, {}),
        ("default", True, {"exclude": True}),
        ("off", False, {"enabled": False}),
        ("off", True, {"enabled": False}),  # nothing to hide when it does not reason
        ("low", False, {"effort": "low"}),
        ("high", True, {"effort": "high", "exclude": True}),
        ("xhigh", False, {"effort": "xhigh"}),
    ],
)
def test_the_reasoning_request_follows_effort_and_hide(tmp_path, effort, hide, sent):
    s = _settings(
        tmp_path,
        file_json={
            **COMMITTED,
            "openrouter_reasoning_effort": effort,
            "openrouter_reasoning_hide": hide,
        },
    )
    assert s.openrouter_reasoning_request() == sent


def test_an_unknown_reasoning_effort_is_refused(tmp_path):
    with pytest.raises(ValueError):
        _settings(tmp_path, "OPENROUTER_REASONING_EFFORT=extreme\n")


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


# ---- the committed file ------------------------------------------------------------------------


def secret_fields() -> set[str]:
    """Settings that come from .env or the environment only, never from settings.json."""
    secrets = {n for n, f in Settings.model_fields.items() if "SecretStr" in str(f.annotation)}
    return secrets | set(config.ENV_ONLY)


def test_the_committed_settings_json_has_exactly_the_non_secret_settings():
    """A setting added to `Settings` but not to settings.json (or the reverse) is caught here."""
    assert set(COMMITTED) == set(Settings.model_fields) - secret_fields()


def test_the_committed_settings_json_validates_on_its_own(tmp_path, monkeypatch):
    for name in secret_fields():
        monkeypatch.delenv(name.upper(), raising=False)
    s = _settings(tmp_path)
    assert s.models.model_dump() == COMMITTED["models"]


# ---- where does each value come from? ----------------------------------------------------------


def test_sources_say_where_each_setting_comes_from(tmp_path, monkeypatch):
    cls = _class(tmp_path, "GEMINI_MODEL=m\nOPENROUTER_API_KEY=k\n")
    monkeypatch.setenv("TURN_TIMEOUT_S", "7")
    where = sources_of(cls)
    assert where["turn_timeout_s"] == "environment"
    assert where["gemini_model"] == ".env" and where["openrouter_api_key"] == ".env"
    assert where["models"] == "settings.json"
    assert where["search_api_key"] == "not set"


def test_the_listing_shows_secrets_only_as_set_or_not_set(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "Settings", _class(tmp_path, "GEMINI_API_KEY=sekret123\n"))
    text = describe(config.Settings())
    assert "sekret123" not in text
    assert "gemini_api_key" in text and "'set'" in text
    assert "Which of gemini_model" in text  # the description of each setting is listed too
    assert isinstance(config.Settings().gemini_api_key, SecretStr)


# ---- limits and rate limits ---------------------------------------------------------------------


def test_settings_json_limits_match_the_limits_model_exactly():
    from src.config import Limits

    assert set(COMMITTED["limits"]) == set(Limits.model_fields)


def test_every_registered_tool_has_a_rate_limit_and_no_entry_is_stale():
    from src.backend.harness.registry import ToolRegistry
    from src.backend.tools.application_tools import register_application_tools
    from src.backend.tools.chat_tools import register_chat_tools
    from src.backend.tools.fit_tools import register_fit_tools
    from src.backend.tools.memory_tools import register_memory_tools
    from src.backend.tools.parse_tools import register_parse_tools
    from src.backend.tools.research_tools import register_research_tools

    registry = ToolRegistry()
    for register in (
        register_chat_tools,
        register_application_tools,
        register_memory_tools,
        register_parse_tools,
        register_fit_tools,
        register_research_tools,
    ):
        register(registry)
    assert all(registry.get(n).rate_limit is not None for n in registry.names())
    assert set(COMMITTED["rate_limits"]) == set(registry.names())


def test_a_registered_tool_gets_its_limit_from_settings(monkeypatch):
    from src.backend.harness.spec import rate_limit
    from src.config import RateLimitSetting

    monkeypatch.setitem(
        config.settings.rate_limits, "score_jobs", RateLimitSetting(calls=2, per_seconds=30)
    )
    assert (rate_limit("score_jobs").calls, rate_limit("score_jobs").per_seconds) == (2, 30)
    with pytest.raises(KeyError, match="no rate_limits entry"):
        rate_limit("no_such_tool")


def test_a_missing_limit_fails_and_is_named(tmp_path, monkeypatch):
    broken = {
        **COMMITTED,
        "limits": {k: v for k, v in COMMITTED["limits"].items() if k != "max_jds"},
    }
    monkeypatch.setattr(config, "Settings", _class(tmp_path, file_json=broken))
    with pytest.raises(RuntimeError, match="limits"):
        config.load_settings()


def test_one_limit_can_be_overridden_from_the_environment(tmp_path, monkeypatch):
    monkeypatch.setenv("LIMITS__MAX_JDS", "2")
    s = _settings(tmp_path)
    assert s.limits.max_jds == 2
    assert s.limits.concurrency == COMMITTED["limits"]["concurrency"]  # the rest is untouched
    assert sources_of(_class(tmp_path), s)["limits.max_jds"] == "environment"
    assert sources_of(_class(tmp_path), s)["limits.concurrency"] == "settings.json"


def test_a_secret_name_nested_in_settings_json_is_refused(tmp_path):
    with pytest.raises(ValueError, match=r"limits\.api_key"):
        _settings(
            tmp_path, file_json={**COMMITTED, "limits": {**COMMITTED["limits"], "api_key": "x"}}
        )


def test_user_id_comes_from_env_and_is_refused_in_settings_json(tmp_path):
    assert _settings(tmp_path, "USER_ID=demo-user\n").user_id == "demo-user"
    assert _settings(tmp_path).user_id is None
    with pytest.raises(ValueError, match="user_id belongs in .env"):
        _settings(tmp_path, file_json={**COMMITTED, "user_id": "demo-user"})


def test_ollama_provider_needs_no_key_and_builds_a_local_model(tmp_path):
    s = _settings(tmp_path, "MODELS__SCORING=local_model\n")
    assert s.active_model == s.local_model
    assert s.provider_key("ollama") is None and not s.needs_key("ollama")
    assert s.key_env_name("ollama") == ""
    assert s.needs_key("gemini") and s.needs_key("openrouter")
    llm = s.build_llm("scoring")
    assert llm.model == f"ollama_chat/{s.local_model}"
    assert llm._additional_args["api_base"] == s.ollama_base_url


def test_local_model_runs_without_thinking_and_others_get_no_think_option(tmp_path):
    s = _settings(tmp_path, "MODELS__ADVISOR=local_model\n")
    assert s.build_llm("advisor")._additional_args["think"] is False
    assert "think" not in s.build_llm("scoring")._additional_args  # OpenRouter is unchanged
