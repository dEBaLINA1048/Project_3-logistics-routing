"""Driver roster endpoints."""

from datetime import datetime

from fastapi import APIRouter, HTTPException, Request, status

from app.db.models import DriverRecord
from app.services.driver_profile import IST, _month_start, driver_profile
from app.repositories.drivers import create_driver, list_drivers, remove_driver
from app.repositories.fleet_rules import FleetRuleError
from app.repositories.store import StoreNotWritableError
from app.schemas.fleet import Driver, DriverCreate

router = APIRouter(prefix="/api/v1/drivers", tags=["drivers"])


@router.get("", response_model=list[Driver])
def get_drivers(request: Request) -> list[Driver]:
    return list_drivers(request.app.state.fleet_store)


@router.post("", response_model=Driver, status_code=status.HTTP_201_CREATED)
def post_driver(driver: DriverCreate, request: Request) -> Driver:
    try:
        return create_driver(request.app.state.fleet_store, driver)
    except FleetRuleError as error:
        raise HTTPException(status_code=error.status_code, detail=error.message) from error
    except StoreNotWritableError as error:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(error),
        ) from error


@router.delete("/{driver_id}", response_model=Driver)
def delete_driver(driver_id: str, request: Request) -> Driver:
    """Soft remove: the row stays so old orders keep their history."""
    try:
        return remove_driver(request.app.state.fleet_store, driver_id)
    except FleetRuleError as error:
        raise HTTPException(status_code=error.status_code, detail=error.message) from error
    except StoreNotWritableError as error:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(error),
        ) from error


@router.get("/{driver_id}/profile")
def get_driver_profile(driver_id: str, request: Request) -> dict:
    """Numbers for the driver card: deliveries, on-time share, distance, months and CO2 (see services/driver_profile.py)."""
    store = request.app.state.fleet_store
    if store.sessions is None:
        driver = next((d for d in store.list_records("drivers") if d["id"] == driver_id), None)
        if driver is None:
            raise HTTPException(status_code=404, detail=f"Unknown driver: {driver_id}")
        # Demo data has no customer orders, so the card shows an empty history.
        now = datetime.now(IST)
        return {
            "driver_id": driver_id, "name": driver["name"], "home_hub_id": driver.get("home_hub_id"),
            "rating": driver["rating"], "experience_years": driver["experience_years"], "status": driver["status"],
            "truck_id": driver.get("truck_id"), "best_in_hub": False, "total_deliveries": 0,
            "on_time_percent": None, "total_distance_km": 0, "this_month_deliveries": 0, "last_month_deliveries": 0,
            "this_month_label": now.strftime("%B"), "last_month_label": _month_start(now, 1).strftime("%B"),
            "co2_this_month_kg": 0, "co2_total_kg": 0, "recent_orders": [],
        }
    with store.sessions() as session:
        driver = session.get(DriverRecord, driver_id)
        if driver is None:
            raise HTTPException(status_code=404, detail=f"Unknown driver: {driver_id}")
        return driver_profile(session, driver)
