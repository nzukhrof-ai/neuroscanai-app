"""The settings of the rented server (D256, D257). Without them everything is as in development."""

import pytest
from pydantic import ValidationError

from app.core.config import Settings
from app.main import create_app
from app.reports.registry import make_writer
from tests.conftest import ApiFactory

SERVER = "https://neuroscan.example"


def from_env(monkeypatch: pytest.MonkeyPatch, **values: str) -> Settings:
    for name, value in values.items():
        monkeypatch.setenv(name, value)
    return Settings(_env_file=None)


def test_the_google_address_follows_the_public_address(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert settings.google_callback == "http://localhost:3000/auth/google/callback"
    server = from_env(monkeypatch, FRONTEND_ORIGIN=SERVER, GOOGLE_REDIRECT_URI="")
    assert server.google_callback == f"{SERVER}/auth/google/callback"
    named = from_env(monkeypatch, GOOGLE_REDIRECT_URI="https://other.example/back")
    assert named.google_callback == "https://other.example/back"


def test_the_google_client_gets_that_address(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    server = from_env(
        monkeypatch, FRONTEND_ORIGIN=SERVER, GOOGLE_CLIENT_ID="id", GOOGLE_CLIENT_SECRET="x"
    )
    assert create_app(server).state.google._redirect_uri == f"{SERVER}/auth/google/callback"


def test_production_needs_https(settings: Settings, monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(ValidationError, match="https"):
        from_env(monkeypatch, APP_ENV="production", FRONTEND_ORIGIN="http://neuroscan.example")


@pytest.mark.parametrize("value", ["", "0m", "-5m", "soon", "30"])
def test_a_keep_alive_that_means_nothing_is_refused(
    settings: Settings, monkeypatch: pytest.MonkeyPatch, value: str
) -> None:
    with pytest.raises(ValidationError):
        from_env(monkeypatch, REPORT_LLM_KEEP_ALIVE=value)


def test_the_report_model_can_stay_loaded_for_good(settings: Settings) -> None:
    for value in ("30m", "-1m"):
        writer = make_writer(settings.model_copy(update={"report_llm_keep_alive": value}))
        assert writer._client._keep_alive == value  # type: ignore[attr-defined]


def test_only_the_public_address_may_call_from_another_page(
    make_api: ApiFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    server = from_env(monkeypatch, FRONTEND_ORIGIN=SERVER, APP_ENV="production")
    client = make_api(app_env="production", frontend_origin=server.frontend_origin)
    asked = {"Access-Control-Request-Method": "POST"}
    own = client.options("/auth/login", headers={"Origin": SERVER, **asked})
    assert own.headers["access-control-allow-origin"] == SERVER
    assert "max-age=31536000" in client.get("/health").headers["strict-transport-security"]
    other = client.options("/auth/login", headers={"Origin": "https://localhost:8443", **asked})
    assert "access-control-allow-origin" not in other.headers


def test_a_mistake_in_env_is_told_without_the_value(monkeypatch: pytest.MonkeyPatch) -> None:
    # Two lines of .env run together: the text of the error must not show the key behind it.
    monkeypatch.setenv("INFERENCE_MIRRORING", "autoAUDIT_HEAD_KEY=not-a-real-key")
    with pytest.raises(ValidationError) as told:
        Settings(_env_file=None)
    assert "inference_mirroring" in str(told.value)
    assert "not-a-real-key" not in str(told.value)


def test_2d_images_are_converted_first_unless_switched_off(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert settings.robust_2d_preprocess == "on"
    assert from_env(monkeypatch, ROBUST_2D_PREPROCESS="off").robust_2d_preprocess == "off"
    with pytest.raises(ValidationError):
        from_env(monkeypatch, ROBUST_2D_PREPROCESS="maybe")
