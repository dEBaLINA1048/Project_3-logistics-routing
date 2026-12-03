"""Environment-backed application settings."""

import os
from dataclasses import dataclass

from dotenv import load_dotenv

APP_NAME = "PrithibiRoute Backend API"
API_VERSION = "1.0.0"

load_dotenv()


@dataclass(frozen=True)
class Settings:
    """Settings loaded from environment variables."""

    data_source: str
    postgres_host: str
    postgres_port: int
    postgres_user: str
    postgres_password: str
    postgres_database: str
    postgres_seed_demo_data: bool
    geocoder_user_agent: str
    sqlite_path: str
    database_url: str
    migration_database_url: str
    routing_url: str


def get_settings() -> Settings:
    """Load settings; PostgreSQL is the runtime default.

    `sqlite` keeps everything in one local file (no database server needed) and
    `demo` serves the read-only JSON fixtures; both are for local use only.
    """
    data_source = os.getenv("DATA_SOURCE", "postgres").strip().lower()
    if data_source not in {"postgres", "sqlite", "demo"}:
        raise ValueError("DATA_SOURCE must be 'postgres', 'sqlite' or 'demo'.")
    return Settings(
        data_source=data_source,
        postgres_host=os.getenv("POSTGRES_HOST", "127.0.0.1").strip(),
        postgres_port=int(os.getenv("POSTGRES_PORT", "5432")),
        postgres_user=os.getenv("POSTGRES_USER", "prithibiroute_app").strip(),
        postgres_password=os.getenv("POSTGRES_PASSWORD", ""),
        postgres_database=os.getenv("POSTGRES_DATABASE", "prithibiroute").strip(),
        postgres_seed_demo_data=os.getenv("POSTGRES_SEED_DEMO_DATA", "true").lower()
        in {"1", "true", "yes", "on"},
        geocoder_user_agent=os.getenv(
            "GEOCODER_USER_AGENT", "PrithibiRoute/1.0 (logistics order routing)"
        ).strip(),
        sqlite_path=os.getenv("SQLITE_PATH", "data/prithibiroute.sqlite").strip(),
        database_url=os.getenv("DATABASE_URL", "").strip(),
        migration_database_url=os.getenv("MIGRATION_DATABASE_URL", "").strip(),
        routing_url=os.getenv(
            "ROUTING_URL",
            "https://router.project-osrm.org/route/v1/driving",
        ).strip(),
    )
