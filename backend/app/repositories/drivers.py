"""Driver data access."""

from typing import Any

from app.repositories.fleet_rules import create_driver_record, remove_driver_record
from app.repositories.store import FleetStore, StoreNotWritableError
from app.schemas.fleet import Driver, DriverCreate


def list_drivers(store: FleetStore) -> list[Driver]:
    return [
        Driver.model_validate(record)
        for record in store.list_records("drivers")
        if not record.get("is_removed")
    ]


def create_driver(store: FleetStore, driver: DriverCreate) -> Driver:
    data = driver.model_dump(mode="json", by_alias=False)
    if store.sessions is None:
        raise StoreNotWritableError("Creating this record requires the PostgreSQL data source.")
    record: dict[str, Any] = create_driver_record(store, data)
    return Driver.model_validate(record)


def remove_driver(store: FleetStore, driver_id: str) -> Driver:
    return Driver.model_validate(remove_driver_record(store, driver_id))
