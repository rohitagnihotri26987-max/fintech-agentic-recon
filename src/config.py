from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    postgres_user: str = Field(default="fintech_admin")
    postgres_password: str = Field(default="local_dev_password")
    postgres_db: str = Field(default="fintech_platform")
    postgres_host: str = Field(default="localhost")
    postgres_port: int = Field(default=5432)
    app_env: str = Field(default="local_rds_mirror")
    log_level: str = Field(default="INFO")

    @property
    def database_url(self) -> str:
        return (
            f"postgresql://{self.postgres_user}:{self.postgres_password}"
            f"@{self.postgres_host}:{self.postgres_port}/{self.postgres_db}"
        )


settings = Settings()
