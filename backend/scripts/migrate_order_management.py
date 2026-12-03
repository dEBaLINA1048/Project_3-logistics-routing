"""Create application tables and migrate existing facility rows into hub tables."""

from app.core.config import get_settings
from app.db.models import Base
from app.db.postgres import (
    _seed_empty_database,
    postgres_engine,
    seed_address_catalog,
    sync_hubs_from_facilities,
)
from sqlalchemy import inspect, text
from sqlalchemy.orm import sessionmaker


def main() -> None:
    settings = get_settings()
    if settings.data_source != "postgres":
        raise RuntimeError("Order management migrations require DATA_SOURCE=postgres.")
    engine = postgres_engine(settings, migration=True)
    try:
        with engine.connect() as connection:
            connection.execute(text("SELECT 1"))
        Base.metadata.create_all(engine)
        # create_all does not add columns to existing tables; retain old orders
        # while adding the backend-computed assignment distance.
        if "mother_hub_distance_km" not in {
            column["name"] for column in inspect(engine).get_columns("orders")
        }:
            with engine.begin() as connection:
                connection.execute(
                    text(
                        "ALTER TABLE orders ADD COLUMN mother_hub_distance_km "
                        "FLOAT NOT NULL DEFAULT 0"
                    )
                )
        orders_columns = {
            column["name"] for column in inspect(engine).get_columns("orders")
        }
        with engine.begin() as connection:
            if "customer_name" not in orders_columns:
                connection.execute(
                    text(
                        "ALTER TABLE orders ADD COLUMN customer_name "
                        "VARCHAR(120) NOT NULL DEFAULT ''"
                    )
                )
            if "mobile_number" not in orders_columns:
                connection.execute(
                    text(
                        "ALTER TABLE orders ADD COLUMN mobile_number "
                        "VARCHAR(15) NOT NULL DEFAULT ''"
                    )
                )
            if "assigned_driver_id" not in orders_columns:
                connection.execute(
                    text(
                        "ALTER TABLE orders ADD COLUMN assigned_driver_id "
                        "VARCHAR(64)"
                    )
                )
                connection.execute(
                    text(
                        "CREATE INDEX IF NOT EXISTS ix_orders_assigned_driver_id "
                        "ON orders (assigned_driver_id)"
                    )
                )
            if "assigned_truck_id" not in orders_columns:
                connection.execute(
                    text(
                        "ALTER TABLE orders ADD COLUMN assigned_truck_id "
                        "VARCHAR(64)"
                    )
                )
                connection.execute(
                    text(
                        "CREATE INDEX IF NOT EXISTS ix_orders_assigned_truck_id "
                        "ON orders (assigned_truck_id)"
                    )
                )
        order_foreign_keys = inspect(engine).get_foreign_keys("orders")
        with engine.begin() as connection:
            for column, target_table in (
                ("assigned_driver_id", "drivers"),
                ("assigned_truck_id", "trucks"),
            ):
                if not any(
                    foreign_key.get("constrained_columns") == [column]
                    for foreign_key in order_foreign_keys
                ):
                    connection.execute(
                        text(
                            f"ALTER TABLE orders ADD CONSTRAINT "
                            f"fk_orders_{column}_{target_table} "
                            f"FOREIGN KEY ({column}) REFERENCES {target_table} (id) "
                            "ON DELETE RESTRICT"
                        )
                    )
        route_columns = {
            column["name"] for column in inspect(engine).get_columns("order_routes")
        }
        if "route_options" not in route_columns:
            with engine.begin() as connection:
                connection.execute(
                    text(
                        "ALTER TABLE order_routes ADD COLUMN route_options "
                        "JSON NOT NULL DEFAULT '[]'"
                    )
                )
        with engine.begin() as connection:
            connection.execute(
                text(
                    "ALTER TABLE orders DROP CONSTRAINT IF EXISTS ck_orders_priority"
                )
            )
            connection.execute(
                text(
                    "ALTER TABLE orders ADD CONSTRAINT ck_orders_priority "
                    "CHECK (priority IN ('NORMAL', 'URGENT', 'HIGH', 'CRITICAL'))"
                )
            )
        sessions = sessionmaker(bind=engine, expire_on_commit=False)
        if settings.postgres_seed_demo_data:
            _seed_empty_database(sessions)
        sync_hubs_from_facilities(sessions)
        seed_address_catalog(sessions)
    finally:
        engine.dispose()
    print("PostgreSQL schema is up to date; existing facility records were preserved.")


if __name__ == "__main__":
    main()
