import pytest

from tuiflow.errors import ConfigError
from tuiflow.services.auth import TokenEnv


def test_token_env_missing_secret_raises(monkeypatch):
    monkeypatch.delenv("TUIFLOW_TEST_TOKEN", raising=False)
    monkeypatch.setitem(__import__("sys").modules, "keyring", None)  # no keyring fallback
    auth = TokenEnv("api", {"type": "token_env", "token_secret": "TUIFLOW_TEST_TOKEN"})
    with pytest.raises(ConfigError, match="TUIFLOW_TEST_TOKEN"):
        auth.apply_http({})


def test_token_env_without_secret_name_raises():
    with pytest.raises(ConfigError, match="token_secret"):
        TokenEnv("api", {"type": "token_env"}).apply_http({})


def test_token_env_sets_header(monkeypatch):
    monkeypatch.setenv("TUIFLOW_TEST_TOKEN", "abc123")
    out = TokenEnv("api", {"type": "token_env", "token_secret": "TUIFLOW_TEST_TOKEN"}).apply_http({})
    assert out["headers"]["Authorization"] == "Bearer abc123"
