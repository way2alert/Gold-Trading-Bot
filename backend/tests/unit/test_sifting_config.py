"""
Unit tests for secure SiftingIO API key configuration via environment variable.
Project: XAUUSD AI TRADER v2.1
Mode: STRICT PAPER / SIMULATION ONLY

Verifies:
1. SIFTING_API_KEY read via os.getenv("SIFTING_API_KEY").
2. Safe fail-closed exception when missing or blank without leaking secrets.
3. No .env file requirement.
4. Preservation of Massive and TwelveData configurations.
5. Use of dummy keys only during testing.
"""
import os
import sys
import pytest
import sys
from backend.config.settings import Settings, get_sifting_api_key

settings_mod = sys.modules["backend.config.settings"]


def test_get_sifting_api_key_with_dummy_key(monkeypatch):
    """Verifies successful retrieval when SIFTING_API_KEY is set via os.environ."""
    dummy_key = "dummy_sifting_test_token_987654321"
    monkeypatch.setenv("SIFTING_API_KEY", dummy_key)

    retrieved = get_sifting_api_key()
    assert retrieved == dummy_key
    assert len(retrieved) == len(dummy_key)


def test_get_sifting_api_key_missing_fails_safely(monkeypatch):
    """Verifies fail-closed behavior with a clear error message when key is missing."""
    monkeypatch.setattr(settings_mod, "sync_windows_user_env", lambda: None)
    monkeypatch.delenv("SIFTING_API_KEY", raising=False)

    with pytest.raises(ValueError) as exc_info:
        get_sifting_api_key()

    err_msg = str(exc_info.value)
    assert "SIFTING_API_KEY is not configured" in err_msg


def test_get_sifting_api_key_blank_fails_safely(monkeypatch):
    """Verifies fail-closed behavior when key is set to whitespace."""
    monkeypatch.setattr(settings_mod, "sync_windows_user_env", lambda: None)
    monkeypatch.setenv("SIFTING_API_KEY", "   ")

    with pytest.raises(ValueError) as exc_info:
        get_sifting_api_key()

    err_msg = str(exc_info.value)
    assert "SIFTING_API_KEY is not configured" in err_msg


def test_settings_preserves_massive_and_twelvedata_configs():
    """Confirms existing providers remain fully preserved alongside SiftingIO."""
    settings = Settings()

    # SiftingIO fields
    assert hasattr(settings, "SIFTING_API_KEY")
    assert hasattr(settings, "SIFTING_WS_URL")
    assert hasattr(settings, "SIFTING_REST_URL")
    assert "sifting.io" in settings.SIFTING_WS_URL

    # TwelveData fields preserved
    assert hasattr(settings, "TWELVEDATA_API_KEY")
    assert hasattr(settings, "TWELVEDATA_WS_URL")
    assert hasattr(settings, "TWELVEDATA_BASE_URL")

    # Massive fields preserved
    assert hasattr(settings, "MASSIVE_API_KEY")
    assert hasattr(settings, "MASSIVE_WS_URL")
    assert hasattr(settings, "MASSIVE_REST_URL")


def test_no_env_file_required(tmp_path, monkeypatch):
    """Verifies settings instantiation succeeds without a .env file present."""
    monkeypatch.chdir(tmp_path)
    assert not os.path.exists(".env")
    settings = Settings()
    assert settings.APP_ENV in ["development", "test", "paper"]
