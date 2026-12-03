"""Keep a customer order and the driver's trip for it in step.

The control room's plan panel and the driver's screen are built from trips, so
starting an order (ASSIGNED -> IN_TRANSIT) creates a one-parcel trip for the
assigned driver and truck. Delivering or cancelling the order closes that
trip, and a driver handing the parcel over on their trip marks the order
DELIVERED. The trip's tracking_code is the order_id, which links the two.
"""

from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import MotherHubRecord, OrderRecord, SubHubRecord, TripRecord, TruckRecord

# Which status changes make sense; anything else (e.g. DELIVERED -> ASSIGNED) is refused.
ALLOWED_STATUS_CHANGES = {
    "ASSIGNED": {"IN_TRANSIT", "DELIVERED", "CANCELLED"},
    "IN_TRANSIT": {"DELIVERED", "CANCELLED"},
    "DELIVERED": set(),
    "CANCELLED": set(),
}


def trip_id_for(order_id: str) -> str:
    """ORD-20261203-ABC -> TRP-20261203-ABC (stable, so the trip can be found again)."""
    return "TRP-" + order_id.removeprefix("ORD-")


def trip_for_order(session: Session, order_id: str) -> TripRecord | None:
    return session.scalar(select(TripRecord).where(TripRecord.tracking_code == order_id))


def _set_truck_status(session: Session, truck_id: str | None, status: str) -> None:
    truck = session.get(TruckRecord, truck_id) if truck_id else None
    if truck is not None and truck.status != "garage":
        truck.status = status


def start_order_trip(session: Session, order: OrderRecord) -> TripRecord:
    """Create (or resume) the driver's trip for an order that is leaving the hub."""
    trip = trip_for_order(session, order.order_id)
    if trip is None:
        mother = session.get(MotherHubRecord, order.mother_hub_id)
        subhub = session.get(SubHubRecord, order.subhub_id) if order.subhub_id else None
        short_address = order.customer_address.split(",")[0]
        stops = [mother.name if mother else order.mother_hub_id]
        if subhub is not None:
            stops.append(subhub.name)
        stops.append(short_address)
        trip = TripRecord(
            id=trip_id_for(order.order_id),
            driver_id=order.assigned_driver_id,
            truck_id=order.assigned_truck_id,
            source=stops[0][:160],
            destination=order.customer_address[:160],
            route_name=f"{order.order_id}: {' → '.join(stops)}"[:120],
            status="in_progress",
            parcels_total=1,
            parcels_delivered=0,
            estimated_travel_time_minutes=order.estimated_travel_time_minutes,
            is_mock_estimate=False,
            tracking_code=order.order_id,
            origin_facility_id=mother.source_facility_id if mother else None,
            destination_facility_id=subhub.source_facility_id if subhub else None,
            priority="normal" if order.priority == "NORMAL" else "high",
            routing_mode="tiered" if order.route_type == "STANDARD" else "direct",
        )
        session.add(trip)
    else:
        trip.status = "in_progress"
    _set_truck_status(session, order.assigned_truck_id, "on_road")
    return trip


def finish_order_trip(session: Session, order: OrderRecord) -> None:
    """Close the order's trip when the order is delivered or cancelled, and free the truck."""
    trip = trip_for_order(session, order.order_id)
    if trip is not None:
        if order.order_status == "DELIVERED":
            trip.parcels_delivered = trip.parcels_total
            trip.status = "completed"
        else:
            trip.status = "cancelled"
    _set_truck_status(session, order.assigned_truck_id, "idle")


def deliver_order_for_trip(session: Session, trip: TripRecord) -> None:
    """A driver finished an order's trip on their screen: mark that order DELIVERED."""
    if trip.status != "completed" or not trip.tracking_code:
        return
    order = session.scalar(select(OrderRecord).where(OrderRecord.order_id == trip.tracking_code))
    if order is not None and order.order_status in {"ASSIGNED", "IN_TRANSIT"}:
        order.order_status = "DELIVERED"
        order.updated_at = datetime.now(timezone.utc)


def backfill_order_trips(session: Session) -> int:
    """Give every in-transit order without a trip its trip (orders started before trips were linked)."""
    created = 0
    for order in session.scalars(select(OrderRecord).where(OrderRecord.order_status == "IN_TRANSIT")).all():
        if trip_for_order(session, order.order_id) is None:
            start_order_trip(session, order)
            created += 1
    return created
