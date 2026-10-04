from pathlib import Path
from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    app_name: str = "Lecture Copilot"
    environment: str = "development"
    api_prefix: str = "/api/v1"
    course_database_path: Path = Path("storage/courses.sqlite3")
    session_database_path: Path = Path("storage/sessions.sqlite3")
    asr_model_path: Path | None = None
    asr_reuse_worker: bool = True
    asr_timeout_seconds: int = Field(default=180, ge=10, le=600)
    translation_model_path: Path | None = None
    translation_timeout_seconds: int = Field(default=60, ge=10, le=180)
    translation_engine: Literal["local", "deepseek"] = "local"
    deepseek_api_key: str | None = None
    deepseek_base_url: str = "https://api.deepseek.com"
    deepseek_model: str = "deepseek-chat"
    max_upload_mb: int = 100
    parse_max_upload_mb: int = Field(default=20, ge=1, le=100)
    parse_max_files: int = Field(default=4, ge=1, le=20)
    parse_max_pages: int = Field(default=200, ge=1, le=2000)
    parse_timeout_seconds: int = Field(default=60, ge=1, le=600)

    @property
    def max_upload_bytes(self) -> int:
        return self.max_upload_mb * 1024 * 1024

    model_config = SettingsConfigDict(env_prefix="LECTURE_COPILOT_", env_file=".env")


settings = Settings()
