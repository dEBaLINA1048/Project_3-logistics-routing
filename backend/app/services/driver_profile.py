"""Numbers for the driver profile card, worked out from the driver's delivered orders.

Real (stored): the delivered orders, their customers, hubs, dates and planned route distance.
Estimated: on-time share, time taken and CO2. Orders store no pickup or delivery clock and
no emissions, so time taken is created-to-delivered (it includes the wait before the trip
was started) and CO2 uses the same diesel rates as the route planner.
"""

from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import (
    DriverRecord,
    MotherHubRecord,
    OrderRecord,
    SubHubRecord,
    TruckRecord,
)

IST = timezone(timedelta(hours=5, minutes=30))
# Same rates as the route planner (my-react-app/src/hooks.js): litres per km by vehicle type, kg CO2 per litre of diesel.
LITRES_PER_KM = {"mini_truck": 0.08, "van": 0.09, "truck": 0.2}
CO2_PER_LITRE = 2.68
ON_TIME_ALLOWANCE_MINUTES = 30  # an order counts as on time when delivered within its estimate plus this
LIST_LIMIT = 10


def _aware(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def _co2_kg(distance_km: float, truck: TruckRecord | None) -> float:
    rate = LITRES_PER_KM.get(truck.vehicle_type if truck else "", 0.15)
    payload = truck.payload_kg if truck else 0
    return distance_km * rate * (1 + payload / 30000) * CO2_PER_LITRE


def _month_start(moment: datetime, back: int = 0) -> datetime:
    year, month = moment.year, moment.month - back
    while month < 1:
        month += 12
        year -= 1
    return datetime(year, month, 1, tzinfo=IST)


def driver_profile(session: Session, driver: DriverRecord, *, now: datetime | None = None) -> dict[str, Any]:
    now = (now or datetime.now(IST)).astimezone(IST)
    orders = session.scalars(
        select(OrderRecord)
        .where(OrderRecord.assigned_driver_id == driver.id, OrderRecord.order_status == "DELIVERED")
        .order_by(OrderRecord.updated_at.desc())
    ).all()
    trucks = {t.id: t for t in session.scalars(select(TruckRecord))}
    mothers = {m.id: m.name for m in session.scalars(select(MotherHubRecord))}
    subs = {s.id: s.name for s in session.scalars(select(SubHubRecord))}

    this_start, last_start = _month_start(now), _month_start(now, 1)
    rows: list[dict[str, Any]] = []
    on_time = km = co2 = 0.0
    this_count = last_count = 0
    co2_this = 0.0
    for order in orders:
        delivered_at = _aware(order.updated_at).astimezone(IST)
        taken = max((delivered_at - _aware(order.created_at)).total_seconds() / 60, 0)
        km += order.route_distance_km
        order_co2 = _co2_kg(order.route_distance_km, trucks.get(order.assigned_truck_id))
        co2 += order_co2
        if taken <= order.estimated_travel_time_minutes + ON_TIME_ALLOWANCE_MINUTES:
            on_time += 1
        if delivered_at >= this_start:
            this_count += 1
            co2_this += order_co2
        elif delivered_at >= last_start:
            last_count += 1
        if len(rows) < LIST_LIMIT:
            rows.append(
                {
                    "order_id": order.order_id,
                    "customer_name": order.customer_name,
                    "from_hub": mothers.get(order.mother_hub_id, ""),
                    "via_subhub": subs.get(order.subhub_id) if order.subhub_id else None,
                    "to_address": order.customer_address,
                    "delivered_at": delivered_at.isoformat(),
                    "minutes_taken": round(taken),
                    "distance_km": round(order.route_distance_km, 1),
                }
            )
    total = len(orders)
    best = None
    if driver.home_hub_id and not driver.is_removed:
        mates = session.scalars(
            select(DriverRecord).where(
                DriverRecord.home_hub_id == driver.home_hub_id, DriverRecord.is_removed.is_(False)
            )
        ).all()
        if mates:
            top = max(mates, key=lambda d: (d.rating, d.experience_years, d.id))
            best = top.id == driver.id
    return {
        "driver_id": driver.id,
        "name": driver.name,
        "home_hub_id": driver.home_hub_id,
        "rating": driver.rating,
        "experience_years": driver.experience_years,
        "status": driver.status,
        "truck_id": driver.truck_id,
        "best_in_hub": bool(best),
        "total_deliveries": total,
        "on_time_percent": round(100 * on_time / total) if total else None,
        "total_distance_km": round(km, 1),
        "this_month_deliveries": this_count,
        "last_month_deliveries": last_count,
        "this_month_label": now.strftime("%B"),
        "last_month_label": last_start.strftime("%B"),
        "co2_this_month_kg": round(co2_this, 1),
        "co2_total_kg": round(co2, 1),
        "recent_orders": rows,
    }
