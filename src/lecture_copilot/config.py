from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    app_name: str = "Lecture Copilot"
    environment: str = "development"
    api_prefix: str = "/api/v1"
    max_upload_mb: int = 100

    @property
    def max_upload_bytes(self) -> int:
        return self.max_upload_mb * 1024 * 1024

    model_config = SettingsConfigDict(env_prefix="LECTURE_COPILOT_", env_file=".env")


settings = Settings()
