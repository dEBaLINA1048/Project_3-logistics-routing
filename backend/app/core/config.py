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
    geocoder_url: str
    sqlite_path: str
    auto_migrate: bool
    database_url: str
    migration_database_url: str
    routing_url: str
    delivery_rate_per_km: float
    priority_fee_rate: float


DATA_SOURCE_ALIASES = {
    "postgresql": "postgres",
    "postgre": "postgres",
    "pg": "postgres",
    "sqlite3": "sqlite",
    "": "postgres",
}


def get_settings() -> Settings:
    """Load settings; PostgreSQL is the runtime default.

    `sqlite` keeps everything in one local file (no database server needed) and
    `demo` serves the read-only JSON fixtures; both are for local use only.
    """
    raw = os.getenv("DATA_SOURCE", "postgres")
    # Hosting dashboards often keep quotes or spaces typed around a value; accept common spellings too.
    value = raw.strip().strip("'\"").strip().lower()
    data_source = DATA_SOURCE_ALIASES.get(value, value)
    if data_source not in {"postgres", "sqlite", "demo"}:
        hint = (
            " MySQL is no longer supported; use 'sqlite' (no database server needed) or"
            " 'postgres' with DATABASE_URL."
            if data_source == "mysql"
            else ""
        )
        raise ValueError(
            f"DATA_SOURCE must be 'postgres', 'sqlite' or 'demo', not {raw!r}.{hint}"
        )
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
        geocoder_url=os.getenv(
            "GEOCODER_URL", "https://nominatim.openstreetmap.org/search"
        ).strip(),
        sqlite_path=os.getenv("SQLITE_PATH", "data/prithibiroute.sqlite").strip(),
        # Run the PostgreSQL migration at startup; for hosts with no shell (e.g. Render free plan).
        auto_migrate=os.getenv("DB_AUTO_MIGRATE", "false").strip().lower()
        in {"1", "true", "yes", "on"},
        database_url=os.getenv("DATABASE_URL", "").strip(),
        migration_database_url=os.getenv("MIGRATION_DATABASE_URL", "").strip(),
        routing_url=os.getenv(
            "ROUTING_URL",
            "https://router.project-osrm.org/route/v1/driving",
        ).strip(),
        # Delivery pricing: a flat rate per route kilometre, and the priority fee on top.
        delivery_rate_per_km=float(os.getenv("DELIVERY_RATE_PER_KM", "8")),
        priority_fee_rate=float(os.getenv("PRIORITY_FEE_RATE", "0.30")),
    )
