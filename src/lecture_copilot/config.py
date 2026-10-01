from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    app_name: str = "Lecture Copilot"
    environment: str = "development"
    api_prefix: str = "/api/v1"

    model_config = SettingsConfigDict(env_prefix="LECTURE_COPILOT_", env_file=".env")


settings = Settings()
