"""PostgreSQL schema migration: create missing tables/columns, then seed and sync data.

Safe to run on every start: it never drops tables or deletes rows. Used by
`python -m scripts.migrate_order_management` and, when DB_AUTO_MIGRATE=true,
by the API at startup (for hosts such as Render's free plan with no shell).
"""

from sqlalchemy import inspect, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import sessionmaker

from app.core.config import Settings
from app.db.models import Base
from app.db.postgres import (
    _seed_empty_database,
    seed_address_catalog,
    seed_hub_fleet,
    sync_hubs_from_facilities,
    sync_order_trips,
)


def migrate_order_management(engine: Engine, settings: Settings) -> None:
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
    for table in ("drivers", "trucks"):
        if "home_hub_id" not in {
            column["name"] for column in inspect(engine).get_columns(table)
        }:
            with engine.begin() as connection:
                connection.execute(
                    text(f"ALTER TABLE {table} ADD COLUMN home_hub_id VARCHAR(64)")
                )
                connection.execute(
                    text(
                        f"CREATE INDEX IF NOT EXISTS ix_{table}_home_hub_id "
                        f"ON {table} (home_hub_id)"
                    )
                )
    for table in ("drivers", "trucks"):
        if "is_removed" not in {
            column["name"] for column in inspect(engine).get_columns(table)
        }:
            with engine.begin() as connection:
                connection.execute(
                    text(
                        f"ALTER TABLE {table} ADD COLUMN is_removed "
                        "BOOLEAN NOT NULL DEFAULT FALSE"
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
    # The driver's own route pick, and messages that came from a driver.
    if "driver_pref" not in {
        column["name"] for column in inspect(engine).get_columns("route_plans")
    }:
        with engine.begin() as connection:
            connection.execute(
                text("ALTER TABLE route_plans ADD COLUMN driver_pref VARCHAR(16)")
            )
    if "from_driver" not in {
        column["name"] for column in inspect(engine).get_columns("messages")
    }:
        with engine.begin() as connection:
            connection.execute(
                text(
                    "ALTER TABLE messages ADD COLUMN from_driver "
                    "BOOLEAN NOT NULL DEFAULT FALSE"
                )
            )
    # Pricing columns: backfill existing orders from their route distance.
    with engine.begin() as connection:
        orders_columns = {
            column["name"] for column in inspect(engine).get_columns("orders")
        }
        for column in ("delivery_charge", "priority_fee", "total_charge"):
            if column not in orders_columns:
                connection.execute(
                    text(
                        f"ALTER TABLE orders ADD COLUMN {column} "
                        "FLOAT NOT NULL DEFAULT 0"
                    )
                )
        connection.execute(
            text(
                "UPDATE orders SET "
                "delivery_charge = ROUND(route_distance_km * :rate), "
                "priority_fee = CASE WHEN priority <> 'NORMAL' "
                "THEN ROUND(route_distance_km * :rate * :fee) ELSE 0 END, "
                "total_charge = ROUND(route_distance_km * :rate * "
                "(CASE WHEN priority <> 'NORMAL' THEN 1 + :fee ELSE 1 END)) "
                "WHERE delivery_charge = 0"
            ),
            {
                "rate": settings.delivery_rate_per_km,
                "fee": settings.priority_fee_rate,
            },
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
    seed_hub_fleet(sessions, settings.postgres_seed_demo_data)
    seed_address_catalog(sessions)
    sync_order_trips(sessions)
