"""Every setting comes from the environment (or a local .env); .env.example lists each one."""

from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    # Empty: SQLite in DATA_DIR (no setup). postgres://user:pass@host:port/db: PostgreSQL.
    database_url: str = ""
    data_dir: str = ".run/data"
    # Empty: no Conductor server; the API runs and a digest answers 503 until one is named.
    conductor_server_url: str = ""
    host: str = "0.0.0.0"  # noqa: S104 - a service in a container listens on every interface
    api_port: int = 18110
    web_concurrency: int = 2
    log_level: str = "INFO"

    def database(self) -> str:
        """DATABASE_URL, or the SQLite file under DATA_DIR."""
        return self.database_url or f"sqlite:///{(Path(self.data_dir) / 'app.db').resolve()}"
