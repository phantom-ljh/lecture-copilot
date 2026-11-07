from pathlib import Path

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    app_name: str = "Lecture Copilot"
    environment: str = "development"
    network_origin: str | None = None
    network_access_token: SecretStr | None = Field(default=None, repr=False)
    api_prefix: str = "/api/v1"
    course_database_path: Path = Path("storage/courses.sqlite3")
    session_database_path: Path = Path("storage/sessions.sqlite3")
    asr_model_path: Path | None = None
    preview_asr_model_path: Path | None = None
    online_asr_manifest_path: Path | None = None
    online_asr_manifest_sha256: str | None = Field(default=None, pattern=r'^[0-9a-f]{64}$')
    asr_reuse_worker: bool = True
    enable_live_preview: bool = False
    enable_preview_word_agreement: bool = False
    enable_preview_temperature_zero: bool = False
    enable_preview_text_decode: bool = False
    enable_preview_startup_warmup: bool = False
    enable_pipeline_startup_warmup: bool = False
    enable_formal_text_decode: bool = False
    enable_shared_asr_lane: bool = False
    preview_beam_size: int = Field(default=3, ge=3, le=5)
    preview_cpu_threads: int = Field(default=2, ge=2, le=4)
    enable_preview_alignment_first: bool = True
    enable_preview_formal_priority: bool = True
    preview_formal_wait_seconds: float = Field(default=0, ge=0, le=10, allow_inf_nan=False)
    enable_preview_busy_recovery: bool = False
    asr_timeout_seconds: int = Field(default=180, ge=10, le=600)
    translation_model_path: Path | None = None
    translation_reuse_worker: bool = True
    translation_timeout_seconds: int = Field(default=60, ge=10, le=180)
    summary_endpoint: str | None = None
    summary_model_name: str | None = None
    summary_timeout_seconds: int = Field(default=90, ge=10, le=300)
    max_upload_mb: int = 100
    parse_max_upload_mb: int = Field(default=20, ge=1, le=100)
    parse_max_files: int = Field(default=4, ge=1, le=20)
    parse_max_pages: int = Field(default=200, ge=1, le=2000)
    parse_timeout_seconds: int = Field(default=60, ge=1, le=600)

    @field_validator("preview_beam_size", mode="before")
    @classmethod
    def bounded_preview_beam(cls, value):
        if type(value) is str and value in ("3", "5"):
            value = int(value)
        if type(value) is not int or value not in (3, 5):
            raise ValueError("preview_beam_size must be 3 or 5")
        return value

    @field_validator("preview_cpu_threads", mode="before")
    @classmethod
    def bounded_preview_threads(cls, value):
        if type(value) is str and value in ("2", "4"):
            value = int(value)
        if type(value) is not int or value not in (2, 4):
            raise ValueError("preview_cpu_threads must be 2 or 4")
        return value

    @model_validator(mode="after")
    def validate_network(self):
        from urllib.parse import urlsplit

        if self.enable_shared_asr_lane and self.preview_formal_wait_seconds:
            raise ValueError('bounded preview waiting requires independent ASR workers')

        if (self.online_asr_manifest_path is None) != (self.online_asr_manifest_sha256 is None):
            raise ValueError('online ASR requires both local model manifest and its pinned SHA-256')
        if self.enable_formal_text_decode and not self.asr_reuse_worker:
            raise ValueError('formal text decoding requires the reusable ASR worker')
        if self.enable_shared_asr_lane and (not self.enable_live_preview or not self.asr_reuse_worker
                                           or not self.enable_preview_formal_priority):
            raise ValueError('shared ASR lane requires live preview, formal priority and a reusable ASR worker')
        if self.enable_pipeline_startup_warmup and (
                self.asr_model_path is None or self.translation_model_path is None
                or not self.asr_reuse_worker or not self.translation_reuse_worker):
            raise ValueError('pipeline warmup requires reusable server ASR and translation models')
        if self.enable_preview_startup_warmup and (
                not self.enable_live_preview or self.translation_model_path is None
                or (self.preview_asr_model_path or self.asr_model_path) is None):
            raise ValueError('preview startup warmup requires enabled preview and server ASR/MT models')
        if (self.network_origin is None) != (self.network_access_token is None):
            raise ValueError("network origin and access token must be configured together")
        if self.network_origin is not None:
            origin = urlsplit(self.network_origin)
            if (origin.scheme != "https" or not origin.hostname or origin.username is not None
                    or origin.password is not None
                    or self.network_origin != f"https://{origin.netloc}"
                    or "\\" in origin.netloc
                    or any(c.isspace() for c in self.network_origin)):
                raise ValueError("network origin must be an HTTPS origin without a path")
            # Validate malformed ports as well as origin spelling.
            _ = origin.port
            token = self.network_access_token.get_secret_value()
            if not 32 <= len(token) <= 256 or not token.isascii() or not token.isalnum():
                raise ValueError("network access token must contain 32–256 ASCII letters/digits")
        return self

    @property
    def max_upload_bytes(self) -> int:
        return self.max_upload_mb * 1024 * 1024

    model_config = SettingsConfigDict(env_prefix="LECTURE_COPILOT_", env_file=".env")


settings = Settings()
