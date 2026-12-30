"""Application settings, read from environment variables and the repo-root .env file.

The app refuses to start if a required value is missing or has the wrong type.
"""

from functools import lru_cache
from ipaddress import IPv4Network, IPv6Network, ip_network
from pathlib import Path
from typing import Literal, Self

from pydantic import (
    AnyHttpUrl,
    Field,
    PostgresDsn,
    RedisDsn,
    SecretStr,
    field_validator,
    model_validator,
)
from pydantic_settings import BaseSettings, SettingsConfigDict

from app.core.crypto import decode_master_key
from app.inference.contract import DEFAULT_UNCERTAIN_THRESHOLD

IPNetwork = IPv4Network | IPv6Network

# backend/app/core/config.py -> repo root is three folders up.
REPO_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_BENCHMARKS_FILE = Path("docs/benchmarks/current_models.json")


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=REPO_ROOT / ".env",
        env_file_encoding="utf-8",
        # .env also holds values for docker-compose and the frontend; ignore those here.
        extra="ignore",
        frozen=True,
        # A mistake in .env is told without the value: it could be a key, and logs keep it.
        hide_input_in_errors=True,
    )

    app_env: Literal["development", "test", "production"] = "development"
    frontend_origin: AnyHttpUrl
    database_url: PostgresDsn
    redis_url: RedisDsn
    smtp_host: str = Field(default="localhost", min_length=1)
    smtp_port: int = Field(default=1025, ge=1, le=65535)
    mail_from: str = Field(default="no-reply@neuroscan.local", min_length=3)
    # A real mail server (D256). Empty user name = no sign-in, as Mailpit wants. starttls: port 587;
    # tls: port 465. A password is never sent over an unencrypted connection.
    smtp_username: str = ""
    smtp_password: SecretStr = SecretStr("")
    smtp_security: Literal["none", "starttls", "tls"] = "none"
    # Reverse proxies whose X-Forwarded-For header is believed (comma-separated IPs or networks).
    # Empty means: trust no proxy, use the address of whoever connected.
    trusted_proxies: str = ""
    # Which header of a trusted proxy names the visitor. cf-connecting-ip: only behind a Cloudflare
    # Tunnel, which sets it itself (D256).
    client_ip_header: Literal["x-forwarded-for", "cf-connecting-ip"] = "x-forwarded-for"
    # Multiplies the limits per IP address, for an event where everybody shares one network. The
    # limits per account and the lockout stay as they are (D256).
    shared_network_factor: int = Field(default=1, ge=1, le=20)
    # Signs session tokens (JWT) and CSRF tokens. Random, at least 32 characters, never committed.
    session_secret: SecretStr = Field(min_length=32)
    # Encrypts sensitive database fields (TOTP secrets) and, from M3, the keys of stored files.
    # 32 random bytes as URL-safe base64. Losing it makes that data unreadable: back it up.
    master_key: SecretStr
    # Signs the copy of the newest audit entry that is kept outside the database (D253). Random, at
    # least 32 characters. Empty: nothing is signed, and `app.cli audit-verify` says so.
    audit_head_key: SecretStr = SecretStr("")
    # Sign in with Google (OAuth client from Google Cloud Console). Both empty = feature off.
    google_client_id: str = ""
    google_client_secret: SecretStr = SecretStr("")
    # Must match the redirect URI registered in Google Cloud Console exactly. Empty: made from
    # FRONTEND_ORIGIN (`google_callback`).
    google_redirect_uri: AnyHttpUrl | None = None
    # Where encrypted scan, mask and quarantine files are kept (git-ignored). Files are named by
    # random id only; without MASTER_KEY and the database they cannot be read.
    storage_dir: Path = REPO_ROOT / "storage"
    # A confidence below this marks the result "Uncertain — specialist review recommended"
    # (CLAUDE.md). Applied when a scan is analysed; earlier results keep the flag they got.
    uncertain_threshold: float = Field(default=DEFAULT_UNCERTAIN_THRESHOLD, gt=0.0, lt=1.0)
    # Offline results of the models the app runs, for the Research page (D128, D220). Checked on
    # every request, so a corrected file shows without a restart.
    benchmarks_file: Path = REPO_ROOT / DEFAULT_BENCHMARKS_FILE
    # Folders of the real 2D models, outside the repository (D152). Weights are never committed.
    # GATE2_MODEL_DIR holds gate2_resnet18.zip and gate_results.json; CLS4_MODEL_DIR holds
    # fold0/model.pt ... fold4/model.pt and results.json. Empty: 2D scans fail with
    # "model not available"; there is no fallback to the mock.
    gate2_model_dir: Path | None = None
    cls4_model_dir: Path | None = None
    # The 2D outline and tumor-type models (D185), also outside the repository. SEG2D_MODEL_PATH is
    # the file model_seg2d.pt; CLS2D_CROP_MODEL_DIR holds fold0/model.pt ... fold4/model.pt and
    # calibration_cls2d_crop.json. 2D analysis needs all four settings: if one is empty, 2D scans
    # fail with "model not available".
    seg2d_model_path: Path | None = None
    cls2d_crop_model_dir: Path | None = None
    # Bring every 2D image into the form the 2D models were trained on, before the MRI check (D258,
    # app/inference/real2d/robust.py). off: the models get the image as uploaded, as before D258.
    robust_2d_preprocess: Literal["on", "off"] = "off"
    # Folders of the real 3D models, outside the repository (D171). SEG3D_MODEL_DIR is nnU-Net's
    # trained-model folder (plans.json, dataset.json, dataset_fingerprint.json, fold_0/ and fold_1/
    # checkpoint_final.pth); CLS3D_MODEL_DIR holds model_cls3d.pt and results_cls3d.json. Every file
    # is checked against app/inference/real3d/manifest.py. Empty: 3D scans fail with "model not
    # available"; there is no fallback to the mock.
    seg3d_model_dir: Path | None = None
    cls3d_model_dir: Path | None = None
    # HD-BET's folder (D239), for the brain mask of raw 3D scans: plans.json, dataset.json,
    # dataset_fingerprint.json and fold_all/checkpoint_final.pth. Empty: raw 3D scans fail with
    # "model not available"; scans whose skull is already removed do not need it.
    hdbet_model_dir: Path | None = None
    # Where the 3D models run (D241). auto: an NVIDIA GPU if there is one and the CUDA packages are
    # installed (uv sync --extra cuda), else the CPU. cuda: only the GPU; without one the 3D models
    # do not start.
    inference_device: Literal["auto", "cpu", "cuda"] = "auto"
    # Mirroring the 3D scan while outlining (D241): 8 passes instead of 1 on a GPU (2 on the CPU).
    # auto: on for a GPU, off for the CPU.
    inference_mirroring: Literal["auto", "on", "off"] = "auto"
    # Who writes the report text (B5): "rag-report-1", the local LLM with the reference library,
    # labelled fixed sentences when it is not available; or "mock-report-1", the test writer.
    report_writer: Literal["rag-report-1", "mock-report-1"] = "rag-report-1"
    # The local LLM (Phase 3, D163). Only a loopback address is accepted: no prompt or report
    # leaves this machine (app/rag/llm.py). The models are pulled with `ollama pull`.
    ollama_host: str = "http://127.0.0.1:11434"
    report_llm_model: str = Field(default="llama3.1:8b", min_length=1, max_length=64)
    embed_model: str = Field(default="nomic-embed-text", min_length=1, max_length=64)
    # One report call (D168). A tumor card took about 380 s on a laptop CPU (D167) and about 20 s
    # on a 4 GB laptop GPU; past this limit the report is written with labelled fixed sentences.
    report_llm_timeout_s: float = Field(default=600.0, gt=0, le=1800)
    # How long Ollama keeps the report model loaded after a request (D168). "-1m" = for good, for a
    # server whose GPU holds everything (D257).
    report_llm_keep_alive: str = Field(default="30m", pattern=r"^(-1|[1-9][0-9]{0,3})(s|m|h)$")
    # The reference library index from ml/rag/build_index.py: chunks.jsonl and vectors.npz (D165).
    # Holds paper text: git-ignored, built locally. A relative path is taken from the repo root.
    rag_index_dir: Path = REPO_ROOT / "ml" / "rag"

    @field_validator("google_redirect_uri", mode="before")
    @classmethod
    def _empty_redirect_uri(cls, value: object) -> object:
        return None if isinstance(value, str) and not value.strip() else value

    @model_validator(mode="after")
    def _safe_combinations(self) -> Self:
        if self.smtp_password.get_secret_value() and self.smtp_security == "none":
            raise ValueError("SMTP_PASSWORD needs SMTP_SECURITY=starttls or tls")
        if self.app_env == "production" and self.frontend_origin.scheme != "https":
            raise ValueError("FRONTEND_ORIGIN must start with https:// in production")
        return self

    @field_validator("rag_index_dir", mode="before")
    @classmethod
    def _rag_index_dir_from_repo_root(cls, value: object) -> object:
        if value is None or (isinstance(value, str) and not value.strip()):
            return REPO_ROOT / "ml" / "rag"
        path = Path(str(value))
        return path if path.is_absolute() else REPO_ROOT / path

    @field_validator("ollama_host")
    @classmethod
    def _local_ollama_only(cls, value: str) -> str:
        from app.rag.llm import check_local_host

        return check_local_host(value)

    @field_validator("report_llm_model", "embed_model")
    @classmethod
    def _no_cloud_model(cls, value: str) -> str:
        from app.rag.llm import check_local_model

        return check_local_model(value)

    @field_validator("session_secret")
    @classmethod
    def _refuse_example_secret(cls, value: SecretStr) -> SecretStr:
        if "change-me" in value.get_secret_value():
            raise ValueError("SESSION_SECRET still has the example value; generate a random one")
        return value

    @field_validator("master_key")
    @classmethod
    def _check_master_key(cls, value: SecretStr) -> SecretStr:
        if "change-me" in value.get_secret_value():
            raise ValueError("MASTER_KEY still has the example value; generate a random one")
        decode_master_key(value.get_secret_value())  # refuse to start with a malformed key
        return value

    @field_validator("audit_head_key")
    @classmethod
    def _check_audit_head_key(cls, value: SecretStr) -> SecretStr:
        raw = value.get_secret_value()
        if "change-me" in raw:
            raise ValueError("AUDIT_HEAD_KEY still has the example value; generate a random one")
        if raw and len(raw) < 32:
            raise ValueError("AUDIT_HEAD_KEY must have at least 32 characters")
        return value

    @field_validator("storage_dir", mode="before")
    @classmethod
    def _storage_dir_from_repo_root(cls, value: object) -> object:
        """Empty means the default. A relative path is taken from the repository root, so the
        API and the worker use the same folder whatever directory they are started in."""
        if value is None or (isinstance(value, str) and not value.strip()):
            return REPO_ROOT / "storage"
        path = Path(str(value))
        return path if path.is_absolute() else REPO_ROOT / path

    @field_validator("benchmarks_file", mode="before")
    @classmethod
    def _benchmarks_file_from_repo_root(cls, value: object) -> object:
        """Empty means the default; a relative path is taken from the repository root."""
        if value is None or (isinstance(value, str) and not value.strip()):
            return REPO_ROOT / DEFAULT_BENCHMARKS_FILE
        path = Path(str(value))
        return path if path.is_absolute() else REPO_ROOT / path

    @field_validator(
        "gate2_model_dir",
        "cls4_model_dir",
        "seg2d_model_path",
        "cls2d_crop_model_dir",
        "seg3d_model_dir",
        "cls3d_model_dir",
        "hdbet_model_dir",
        mode="before",
    )
    @classmethod
    def _empty_model_dir(cls, value: object) -> object:
        """Empty means not configured. A relative path is taken from the repository root."""
        if value is None or (isinstance(value, str) and not value.strip()):
            return None
        path = Path(str(value))
        return path if path.is_absolute() else REPO_ROOT / path

    @field_validator("trusted_proxies")
    @classmethod
    def _check_trusted_proxies(cls, value: str) -> str:
        _parse_networks(value)  # refuse to start with a typo in the list
        return value

    @property
    def cors_origin(self) -> str:
        """The frontend origin exactly as browsers send it (no trailing slash)."""
        return str(self.frontend_origin).rstrip("/")

    @property
    def trusted_proxy_networks(self) -> tuple[IPNetwork, ...]:
        return _parse_networks(self.trusted_proxies)

    @field_validator("google_client_id", "google_client_secret")
    @classmethod
    def _refuse_example_google(cls, value: str | SecretStr) -> str | SecretStr:
        raw = value.get_secret_value() if isinstance(value, SecretStr) else value
        if "change-me" in raw:
            raise ValueError("still has the example value; set it or leave it empty")
        return value

    @property
    def google_callback(self) -> str:
        """Where Google sends the browser back to."""
        if self.google_redirect_uri is not None:
            return str(self.google_redirect_uri)
        return f"{self.cors_origin}/auth/google/callback"

    @property
    def google_enabled(self) -> bool:
        return bool(self.google_client_id and self.google_client_secret.get_secret_value())

    @property
    def master_key_bytes(self) -> bytes:
        return decode_master_key(self.master_key.get_secret_value())


def _parse_networks(value: str) -> tuple[IPNetwork, ...]:
    return tuple(ip_network(part.strip()) for part in value.split(",") if part.strip())


@lru_cache
def get_settings() -> Settings:
    return Settings()  # values come from the environment / .env
