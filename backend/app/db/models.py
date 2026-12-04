"""SQLAlchemy models for fleet data stored in PostgreSQL."""

from datetime import datetime, timezone
from typing import Any

from sqlalchemy import Boolean, CheckConstraint, DateTime, Float, ForeignKey, Index, Integer, JSON, String, false
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    """Base class for application database models."""


class DriverRecord(Base):
    __tablename__ = "drivers"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    phone: Mapped[str] = mapped_column(String(32), nullable=False)
    licence_number: Mapped[str] = mapped_column(String(64), nullable=False)
    experience_years: Mapped[int] = mapped_column(Integer, nullable=False)
    rating: Mapped[float] = mapped_column(Float, nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    truck_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    route_name: Mapped[str | None] = mapped_column(String(120), nullable=True)
    # Facility id of the Mother Hub this driver belongs to; orders only use their own hub's fleet.
    home_hub_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    # Soft remove: a driver who left stays in the table so old orders and trips keep their history.
    is_removed: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=false())


class TruckRecord(Base):
    __tablename__ = "trucks"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    registration_number: Mapped[str] = mapped_column(String(64), nullable=False)
    vehicle_type: Mapped[str] = mapped_column(String(64), nullable=False)
    payload_kg: Mapped[float] = mapped_column("Payload", Float, nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    driver_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    route_name: Mapped[str | None] = mapped_column(String(120), nullable=True)
    # Facility id of the Mother Hub this truck is based at.
    home_hub_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    is_removed: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=false())


class FacilityRecord(Base):
    __tablename__ = "facilities"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    name: Mapped[str] = mapped_column(String(160), nullable=False)
    code: Mapped[str] = mapped_column(String(32), nullable=False)
    facility_type: Mapped[str] = mapped_column(String(64), nullable=False)
    tier: Mapped[int] = mapped_column(Integer, nullable=False)
    district: Mapped[str] = mapped_column(String(64), nullable=False)
    city: Mapped[str] = mapped_column(String(64), nullable=False)
    address: Mapped[str] = mapped_column(String(240), nullable=False)
    pincode: Mapped[str] = mapped_column(String(16), nullable=False)
    latitude: Mapped[float] = mapped_column(Float, nullable=False)
    longitude: Mapped[float] = mapped_column(Float, nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False)


class MotherHubRecord(Base):
    __tablename__ = "mother_hubs"
    __table_args__ = (
        CheckConstraint("latitude >= -90 AND latitude <= 90", name="ck_mother_hub_latitude"),
        CheckConstraint("longitude >= -180 AND longitude <= 180", name="ck_mother_hub_longitude"),
    )

    id: Mapped[str] = mapped_column(String(96), primary_key=True)
    source_facility_id: Mapped[str | None] = mapped_column(
        ForeignKey("facilities.id", ondelete="SET NULL"), unique=True
    )
    name: Mapped[str] = mapped_column(String(160), nullable=False)
    address: Mapped[str] = mapped_column(String(240), nullable=False)
    latitude: Mapped[float] = mapped_column(Float, nullable=False)
    longitude: Mapped[float] = mapped_column(Float, nullable=False)
    hub_type: Mapped[str] = mapped_column(String(32), nullable=False, default="mother")
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(timezone.utc)
    )


class SubHubRecord(Base):
    __tablename__ = "sub_hubs"
    __table_args__ = (
        CheckConstraint("latitude >= -90 AND latitude <= 90", name="ck_sub_hub_latitude"),
        CheckConstraint("longitude >= -180 AND longitude <= 180", name="ck_sub_hub_longitude"),
    )

    id: Mapped[str] = mapped_column(String(96), primary_key=True)
    source_facility_id: Mapped[str | None] = mapped_column(
        ForeignKey("facilities.id", ondelete="SET NULL"), unique=True
    )
    name: Mapped[str] = mapped_column(String(160), nullable=False)
    address: Mapped[str] = mapped_column(String(240), nullable=False)
    latitude: Mapped[float] = mapped_column(Float, nullable=False)
    longitude: Mapped[float] = mapped_column(Float, nullable=False)
    hub_type: Mapped[str] = mapped_column(String(32), nullable=False, default="sub")
    parent_mother_hub_id: Mapped[str | None] = mapped_column(
        ForeignKey("mother_hubs.id", ondelete="SET NULL"), index=True
    )
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(timezone.utc)
    )


class AddressRecord(Base):
    """A known delivery address; customer orders may only be placed to these."""

    __tablename__ = "addresses"
    __table_args__ = (
        CheckConstraint("latitude >= -90 AND latitude <= 90", name="ck_address_latitude"),
        CheckConstraint("longitude >= -180 AND longitude <= 180", name="ck_address_longitude"),
    )

    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    name: Mapped[str] = mapped_column(String(120), nullable=False, index=True)
    full_address: Mapped[str] = mapped_column(String(240), nullable=False, unique=True)
    locality: Mapped[str] = mapped_column(String(120), nullable=False)
    city: Mapped[str] = mapped_column(String(64), nullable=False)
    district: Mapped[str] = mapped_column(String(64), nullable=False)
    pincode: Mapped[str] = mapped_column(String(16), nullable=False)
    latitude: Mapped[float] = mapped_column(Float, nullable=False)
    longitude: Mapped[float] = mapped_column(Float, nullable=False)


class OrderIdReservationRecord(Base):
    __tablename__ = "order_id_reservations"

    order_id: Mapped[str] = mapped_column(String(40), primary_key=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(timezone.utc)
    )


class OrderRecord(Base):
    __tablename__ = "orders"
    __table_args__ = (
        Index("ix_orders_priority", "priority"),
        Index("ix_orders_mother_hub_id", "mother_hub_id"),
        Index("ix_orders_created_at", "created_at"),
        CheckConstraint(
            "priority IN ('NORMAL', 'URGENT', 'HIGH', 'CRITICAL')",
            name="ck_orders_priority",
        ),
        CheckConstraint("route_type IN ('STANDARD', 'DIRECT')", name="ck_orders_route_type"),
        CheckConstraint(
            "order_status IN ('ASSIGNED', 'IN_TRANSIT', 'DELIVERED', 'CANCELLED')",
            name="ck_orders_status",
        ),
        CheckConstraint("route_distance_km >= 0", name="ck_orders_route_distance"),
        CheckConstraint(
            "estimated_travel_time_minutes >= 0",
            name="ck_orders_estimated_time",
        ),
        CheckConstraint(
            "customer_latitude >= -90 AND customer_latitude <= 90",
            name="ck_orders_customer_latitude",
        ),
        CheckConstraint(
            "customer_longitude >= -180 AND customer_longitude <= 180",
            name="ck_orders_customer_longitude",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    order_id: Mapped[str] = mapped_column(String(40), nullable=False, unique=True)
    customer_name: Mapped[str] = mapped_column(String(120), nullable=False, default="")
    mobile_number: Mapped[str] = mapped_column(String(15), nullable=False, default="")
    assigned_driver_id: Mapped[str | None] = mapped_column(
        ForeignKey("drivers.id", ondelete="RESTRICT"), nullable=True, index=True
    )
    assigned_truck_id: Mapped[str | None] = mapped_column(
        ForeignKey("trucks.id", ondelete="RESTRICT"), nullable=True, index=True
    )
    customer_address: Mapped[str] = mapped_column(String(500), nullable=False)
    customer_latitude: Mapped[float] = mapped_column(Float, nullable=False)
    customer_longitude: Mapped[float] = mapped_column(Float, nullable=False)
    priority: Mapped[str] = mapped_column(String(16), nullable=False)
    mother_hub_id: Mapped[str] = mapped_column(
        ForeignKey("mother_hubs.id", ondelete="RESTRICT"), nullable=False
    )
    mother_hub_distance_km: Mapped[float] = mapped_column(Float, nullable=False, default=0)
    subhub_id: Mapped[str | None] = mapped_column(
        ForeignKey("sub_hubs.id", ondelete="RESTRICT")
    )
    route_type: Mapped[str] = mapped_column(String(16), nullable=False)
    route_distance_km: Mapped[float] = mapped_column(Float, nullable=False)
    estimated_travel_time_minutes: Mapped[float] = mapped_column(Float, nullable=False)
    # Pricing, computed from the route distance at placement (display only).
    delivery_charge: Mapped[float] = mapped_column(Float, nullable=False, default=0)
    priority_fee: Mapped[float] = mapped_column(Float, nullable=False, default=0)
    total_charge: Mapped[float] = mapped_column(Float, nullable=False, default=0)
    route_coordinates: Mapped[list[list[float]]] = mapped_column(JSON, nullable=False)
    order_status: Mapped[str] = mapped_column(String(24), nullable=False, default="ASSIGNED")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(timezone.utc)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
    )


class OrderRouteRecord(Base):
    __tablename__ = "order_routes"

    order_id: Mapped[str] = mapped_column(
        ForeignKey("orders.order_id", ondelete="CASCADE"), primary_key=True
    )
    stops: Mapped[list[dict[str, Any]]] = mapped_column(JSON, nullable=False)
    geometry: Mapped[list[list[float]]] = mapped_column(JSON, nullable=False)
    distance_km: Mapped[float] = mapped_column(Float, nullable=False)
    duration_minutes: Mapped[float] = mapped_column(Float, nullable=False)
    route_options: Mapped[list[dict[str, Any]]] = mapped_column(JSON, nullable=False, default=list)
    source: Mapped[str] = mapped_column(String(32), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(timezone.utc)
    )


class TripRecord(Base):
    __tablename__ = "trips"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    driver_id: Mapped[str] = mapped_column(String(64), nullable=False)
    truck_id: Mapped[str] = mapped_column(String(64), nullable=False)
    source: Mapped[str] = mapped_column(String(160), nullable=False)
    destination: Mapped[str] = mapped_column(String(160), nullable=False)
    route_name: Mapped[str] = mapped_column(String(120), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    parcels_total: Mapped[int] = mapped_column(Integer, nullable=False)
    parcels_delivered: Mapped[int] = mapped_column(Integer, nullable=False)
    estimated_travel_time_minutes: Mapped[float | None] = mapped_column(
        Float, nullable=True
    )
    estimated_fuel_consumption_liters: Mapped[float | None] = mapped_column(
        Float, nullable=True
    )
    estimated_co2_emissions_kg: Mapped[float | None] = mapped_column(Float, nullable=True)
    is_mock_estimate: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True
    )
    tracking_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    origin_facility_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    destination_facility_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    priority: Mapped[str] = mapped_column(String(16), nullable=False, default="normal")
    routing_mode: Mapped[str] = mapped_column(String(32), nullable=False, default="tiered")


class JourneyEventRecord(Base):
    __tablename__ = "journey_events"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    trip_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    tracking_code: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    facility_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    tier: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(String(64), nullable=False)
    location: Mapped[str] = mapped_column(String(160), nullable=False)
    description: Mapped[str] = mapped_column(String(500), nullable=False)
    occurred_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)


class MessageRecord(Base):
    """A control-room message to one driver; `pref` is set when it announces a route option."""

    __tablename__ = "messages"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    driver_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    text: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    pref: Mapped[str | None] = mapped_column(String(16), nullable=True)
    from_driver: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    read: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)


class DeliveryRecord(Base):
    """One parcel handed over, with the route option in force and the CO₂ it saved against the fastest option."""

    __tablename__ = "deliveries"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    trip_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    driver_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    parcel: Mapped[int] = mapped_column(Integer, nullable=False)
    pref: Mapped[str] = mapped_column(String(16), nullable=False)
    co2_saved_kg: Mapped[float] = mapped_column(Float, nullable=False, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)


class RoutePlanRecord(Base):
    """The route option the control room assigned to a driver, and the one the driver picked himself."""

    __tablename__ = "route_plans"

    driver_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    pref: Mapped[str] = mapped_column(String(16), nullable=False)
    driver_pref: Mapped[str | None] = mapped_column(String(16), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
