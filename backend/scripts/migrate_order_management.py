"""Create application tables and migrate existing facility rows into hub tables."""

from app.core.config import get_settings
from app.db.migrate import migrate_order_management
from app.db.postgres import postgres_engine


def main() -> None:
    settings = get_settings()
    if settings.data_source != "postgres":
        raise RuntimeError("Order management migrations require DATA_SOURCE=postgres.")
    engine = postgres_engine(settings, migration=True)
    try:
        migrate_order_management(engine, settings)
    finally:
        engine.dispose()
    print("PostgreSQL schema is up to date; existing facility records were preserved.")


if __name__ == "__main__":
    main()
