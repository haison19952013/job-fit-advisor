import os

from src.config import Settings


def _settings(tmp_path, env_text: str = "") -> Settings:
    f = tmp_path / ".env"
    f.write_text(env_text, encoding="utf-8")
    return Settings(_env_file=f)


def test_defaults_when_env_file_empty(tmp_path, monkeypatch):
    monkeypatch.delenv("MODEL", raising=False)
    s = _settings(tmp_path)
    assert s.model == Settings.model_fields["model"].default
    assert s.google_api_key is None
    assert s.max_cost_per_request_usd is None


def test_env_file_overrides_default(tmp_path, monkeypatch):
    monkeypatch.delenv("MODEL", raising=False)
    s = _settings(tmp_path, "MODEL=my-model\nMAX_COST_PER_REQUEST_USD=0.05\n")
    assert s.model == "my-model"
    assert s.max_cost_per_request_usd == 0.05


def test_real_env_beats_env_file(tmp_path, monkeypatch):
    monkeypatch.setenv("MODEL", "from-os-env")
    assert _settings(tmp_path, "MODEL=from-file\n").model == "from-os-env"


def test_unknown_keys_ignored_and_secrets_not_printed(tmp_path):
    s = _settings(tmp_path, "GOOGLE_API_KEY=sekret123\nSOMETHING_ELSE=1\n")
    assert "sekret123" not in repr(s) and "sekret123" not in str(s)
    assert s.google_api_key.get_secret_value() == "sekret123"


def test_export_provider_env_does_not_overwrite(tmp_path, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "already-set")
    monkeypatch.delenv("GOOGLE_API_KEY", raising=False)
    _settings(tmp_path, "GOOGLE_API_KEY=g\nANTHROPIC_API_KEY=a\n").export_provider_env()
    assert os.environ["GOOGLE_API_KEY"] == "g"
    assert os.environ["ANTHROPIC_API_KEY"] == "already-set"
    monkeypatch.delenv("GOOGLE_API_KEY", raising=False)
