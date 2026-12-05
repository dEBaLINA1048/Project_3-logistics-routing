"""Trip list endpoints."""

from fastapi import APIRouter, HTTPException, Request, status

from app.db.models import TripRecord
from app.repositories.store import StoreNotWritableError
from app.services.order_trips import deliver_order_for_trip
from app.repositories.trips import create_trip, list_trips
from app.schemas.dispatch import DeliveryCreate
from app.schemas.fleet import DeliveryCreate as NewDeliveryCreate
from app.schemas.fleet import Trip, TripCreate

router = APIRouter(prefix="/api/v1/trips", tags=["trips"])


@router.get("", response_model=list[Trip])
def get_trips(request: Request) -> list[Trip]:
    return list_trips(request.app.state.fleet_store)


@router.post("", response_model=Trip, status_code=status.HTTP_201_CREATED)
def post_trip(trip: TripCreate, request: Request) -> Trip:
    try:
        return create_trip(request.app.state.fleet_store, trip)
    except StoreNotWritableError as error:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(error),
        ) from error


@router.post("/deliveries", response_model=Trip, status_code=status.HTTP_201_CREATED)
def post_delivery_assignment(body: NewDeliveryCreate, request: Request) -> Trip:
    """Create a delivery and automatically route it through West Bengal facilities."""
    store = request.app.state.fleet_store
    drivers = [d for d in store.list_records("drivers") if not d.get("is_removed")]
    trucks = [t for t in store.list_records("trucks") if not t.get("is_removed")]
    facilities = store.list_records("facilities")

    # Only an on-duty driver may be assigned, with their own truck when it is usable, otherwise
    # an idle truck nobody else is driving; never an off-duty driver or a truck in the garage.
    trucks_by_id = {truck["id"]: truck for truck in trucks}
    if body.driver_id:
        driver = next((d for d in drivers if d["id"] == body.driver_id), None)
        if driver is None:
            raise HTTPException(status_code=404, detail=f"Unknown driver: {body.driver_id}")
        if driver.get("status") != "on_duty":
            raise HTTPException(status_code=409, detail=f"Driver {body.driver_id} is off duty")
    else:
        driver = next((d for d in drivers if d.get("status") == "on_duty"), None)
    if driver is None:
        raise HTTPException(status_code=409, detail="No on-duty driver is available")
    own_truck = trucks_by_id.get(driver.get("truck_id") or "")
    if body.truck_id:
        own_truck = trucks_by_id.get(body.truck_id)
        if own_truck is None:
            raise HTTPException(status_code=404, detail=f"Unknown truck: {body.truck_id}")
    truck = (
        own_truck
        if own_truck is not None and own_truck.get("status") != "garage"
        else next(
            (
                v for v in trucks
                if v.get("status") == "idle" and v.get("driver_id") in (None, driver["id"])
            ),
            None,
        )
    )
    if truck is None:
        raise HTTPException(status_code=409, detail="No usable truck is available for the driver")

    tier_one = [f for f in facilities if f.get("tier") == 1]
    origin = next(
        (
            f for f in tier_one
            if body.source.casefold() in f.get("city", "").casefold()
            or f.get("city", "").casefold() in body.source.casefold()
        ),
        tier_one[0] if tier_one else None,
    )
    destination = next(
        (
            f for f in facilities
            if f.get("tier") in (3, 4, 5)
            and (
                body.destination.casefold() in f.get("city", "").casefold()
                or f.get("city", "").casefold() in body.destination.casefold()
            )
        ),
        next((f for f in facilities if f.get("tier") == 3), facilities[0] if facilities else None),
    )
    if origin is None or destination is None:
        raise HTTPException(status_code=409, detail="No West Bengal facility is available")

    routing_mode = "direct" if body.priority == "high" else "tiered"
    route_name = (
        f"Direct: {origin['name']} → {destination['name']}"
        if routing_mode == "direct"
        else f"{origin['name']} → regional sort → {destination['name']}"
    )
    trip = TripCreate(
        driver_id=driver["id"],
        truck_id=truck["id"],
        source=body.source,
        destination=body.destination,
        route_name=route_name,
        status="planned",
        parcels_total=body.parcels_total,
        parcels_delivered=0,
        tracking_code=f"WB-{body.priority.upper()}-{len(store.list_records('trips')) + 1:04d}",
        origin_facility_id=origin["id"],
        destination_facility_id=destination["id"],
        priority=body.priority,
        routing_mode=routing_mode,
    )
    return create_trip(store, trip)


@router.post("/{trip_id}/deliver", response_model=Trip)
def post_delivery(trip_id: str, body: DeliveryCreate, request: Request) -> Trip:
    """Mark the trip's next parcel delivered and log it, with its route option and CO₂ saved, for the control room."""
    try:
        trip = request.app.state.fleet_store.deliver_parcel(trip_id)
    except ValueError as error:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(error)) from error
    if trip is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Unknown trip: {trip_id}")
    sessions = request.app.state.fleet_store.sessions
    if sessions is not None and trip["status"] == "completed":
        # A trip made for a customer order closes that order too.
        with sessions.begin() as session:
            record = session.get(TripRecord, trip_id)
            if record is not None:
                deliver_order_for_trip(session, record)
    if trip["status"] == "completed" and str(trip.get("tracking_code") or "").startswith("ORD-"):
        request.app.state.dispatch.clear_driver_choice(trip["driver_id"])  # customer order finished: pick belonged to it
    request.app.state.dispatch.add_delivery(
        trip_id, trip["driver_id"], trip["parcels_delivered"], body.pref, round(body.co2_saved_kg, 3)
    )
    return Trip.model_validate(trip)
