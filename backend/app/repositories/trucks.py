"""Truck data access."""

from typing import Any

from app.repositories.fleet_rules import create_truck_record, remove_truck_record
from app.repositories.store import FleetStore, StoreNotWritableError
from app.schemas.fleet import Truck, TruckCreate


def list_trucks(store: FleetStore) -> list[Truck]:
    return [
        Truck.model_validate(record)
        for record in store.list_records("trucks")
        if not record.get("is_removed")
    ]


def create_truck(store: FleetStore, truck: TruckCreate) -> Truck:
    data = truck.model_dump(mode="json", by_alias=False)
    if store.sessions is None:
        raise StoreNotWritableError("Creating this record requires the PostgreSQL data source.")
    record: dict[str, Any] = create_truck_record(store, data)
    return Truck.model_validate(record)


def remove_truck(store: FleetStore, truck_id: str) -> Truck:
    return Truck.model_validate(remove_truck_record(store, truck_id))
