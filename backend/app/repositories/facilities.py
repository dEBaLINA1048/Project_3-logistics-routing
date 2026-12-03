"""West Bengal logistics facility data access."""

from typing import Any

from app.repositories.store import FleetStore
from app.schemas.fleet import Facility, FacilityCreate


def list_facilities(store: FleetStore) -> list[Facility]:
    return [Facility.model_validate(record) for record in store.list_records("facilities")]


def create_facility(store: FleetStore, facility: FacilityCreate) -> Facility:
    record: dict[str, Any] = store.create_record(
        "facilities", facility.model_dump(mode="json")
    )
    return Facility.model_validate(record)
