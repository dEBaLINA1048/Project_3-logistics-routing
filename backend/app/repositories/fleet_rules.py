"""Add and remove drivers and trucks, keeping each driver-truck pair inside one Mother Hub."""

from typing import Any
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import (
    DriverRecord,
    MotherHubRecord,
    OrderRecord,
    TripRecord,
    TruckRecord,
)
from app.repositories.store import FleetStore, StoreNotWritableError

ACTIVE_ORDER_STATUSES = ("ASSIGNED", "IN_TRANSIT")
ACTIVE_TRIP_STATUSES = ("planned", "in_progress")


class FleetRuleError(Exception):
    """A fleet change that breaks a rule; carries the HTTP status to answer with."""

    def __init__(self, status_code: int, message: str) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.message = message


def _sessions(store: FleetStore):
    if store.sessions is None:
        raise StoreNotWritableError(
            "Changing drivers and trucks requires the PostgreSQL data source."
        )
    return store.sessions


def _record(row: Any) -> dict[str, Any]:
    return {a.key: getattr(row, a.key) for a in type(row).__mapper__.column_attrs}


def _check_hub(session: Session, hub_id: str | None) -> None:
    if hub_id is None:
        raise FleetRuleError(422, "Choose a home hub.")
    known = session.scalar(
        select(MotherHubRecord.id).where(
            MotherHubRecord.source_facility_id == hub_id,
            MotherHubRecord.is_active.is_(True),
        )
    )
    if known is None:
        raise FleetRuleError(422, "The home hub must be one of the active Mother Hubs.")


def create_driver_record(store: FleetStore, data: dict[str, Any]) -> dict[str, Any]:
    with _sessions(store).begin() as session:
        _check_hub(session, data.get("home_hub_id"))
        truck = None
        if data.get("truck_id"):
            truck = session.get(TruckRecord, data["truck_id"], with_for_update=True)
            if truck is None or truck.is_removed:
                raise FleetRuleError(404, f"Unknown truck: {data['truck_id']}")
            if truck.home_hub_id != data["home_hub_id"]:
                raise FleetRuleError(409, "The truck belongs to a different hub than the driver.")
            if truck.driver_id is not None:
                raise FleetRuleError(409, f"Truck {truck.id} already has a driver.")
        record = {"id": str(uuid4()), **data, "is_removed": False}
        session.add(DriverRecord(**record))
        if truck is not None:
            truck.driver_id = record["id"]
        return record


def create_truck_record(store: FleetStore, data: dict[str, Any]) -> dict[str, Any]:
    with _sessions(store).begin() as session:
        _check_hub(session, data.get("home_hub_id"))
        driver = None
        if data.get("driver_id"):
            driver = session.get(DriverRecord, data["driver_id"], with_for_update=True)
            if driver is None or driver.is_removed:
                raise FleetRuleError(404, f"Unknown driver: {data['driver_id']}")
            if driver.home_hub_id != data["home_hub_id"]:
                raise FleetRuleError(409, "The driver belongs to a different hub than the truck.")
            if driver.truck_id is not None:
                raise FleetRuleError(409, f"Driver {driver.id} already has a truck.")
        record = {"id": str(uuid4()), **data, "is_removed": False}
        session.add(TruckRecord(**record))
        if driver is not None:
            driver.truck_id = record["id"]
        return record


def _on_active_delivery(session: Session, *, driver_id: str | None, truck_id: str | None) -> bool:
    order_column = OrderRecord.assigned_driver_id if driver_id else OrderRecord.assigned_truck_id
    trip_column = TripRecord.driver_id if driver_id else TripRecord.truck_id
    key = driver_id or truck_id
    return bool(
        session.scalar(
            select(OrderRecord.order_id).where(
                order_column == key, OrderRecord.order_status.in_(ACTIVE_ORDER_STATUSES)
            ).limit(1)
        )
        or session.scalar(
            select(TripRecord.id).where(
                trip_column == key, TripRecord.status.in_(ACTIVE_TRIP_STATUSES)
            ).limit(1)
        )
    )


def remove_driver_record(store: FleetStore, driver_id: str) -> dict[str, Any]:
    with _sessions(store).begin() as session:
        driver = session.get(DriverRecord, driver_id, with_for_update=True)
        if driver is None or driver.is_removed:
            raise FleetRuleError(404, f"Unknown driver: {driver_id}")
        if _on_active_delivery(session, driver_id=driver.id, truck_id=None):
            raise FleetRuleError(
                409, f"{driver.name} is on an active order or trip and cannot be removed yet."
            )
        # The truck stays in its hub, unassigned, until a new driver is added to it.
        for truck in session.scalars(
            select(TruckRecord).where(TruckRecord.driver_id == driver.id)
        ):
            truck.driver_id = None
        driver.is_removed = True
        driver.truck_id = None
        driver.status = "off_duty"
        return _record(driver)


def remove_truck_record(store: FleetStore, truck_id: str) -> dict[str, Any]:
    with _sessions(store).begin() as session:
        truck = session.get(TruckRecord, truck_id, with_for_update=True)
        if truck is None or truck.is_removed:
            raise FleetRuleError(404, f"Unknown truck: {truck_id}")
        if _on_active_delivery(session, driver_id=None, truck_id=truck.id):
            raise FleetRuleError(
                409, f"Truck {truck.registration_number} is on an active order or trip and cannot be removed yet."
            )
        for driver in session.scalars(
            select(DriverRecord).where(DriverRecord.truck_id == truck.id)
        ):
            driver.truck_id = None
        truck.is_removed = True
        truck.driver_id = None
        truck.status = "garage"
        return _record(truck)
