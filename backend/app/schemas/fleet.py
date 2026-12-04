"""Schemas for demo fleet, driver, and trip records."""

from datetime import datetime
from typing import Literal

from pydantic import AliasChoices, BaseModel, ConfigDict, Field, model_validator


class DriverCreate(BaseModel):
    """Validated fields for creating a driver."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=120)
    phone: str = Field(pattern=r"^\d{10}$")
    licence_number: str = Field(min_length=1, max_length=64)
    experience_years: int = Field(ge=0)
    rating: float = Field(default=0, ge=0, le=5)
    status: Literal["on_duty", "off_duty"] = "off_duty"
    truck_id: str | None = None
    route_name: str | None = None
    home_hub_id: str | None = Field(default=None, max_length=64)


class Driver(DriverCreate):
    """Driver roster record with generated identifier."""

    id: str
    is_removed: bool = False


class TruckCreate(BaseModel):
    """Validated fields for creating a truck."""

    model_config = ConfigDict(extra="forbid")

    registration_number: str = Field(min_length=1, max_length=64)
    vehicle_type: str = Field(min_length=1, max_length=64)
    payload_kg: float = Field(
        default=1000,  # placeholder only: orders have no weight yet, so the add form does not ask for it
        alias="Payload",
        validation_alias=AliasChoices("Payload", "payload_kg"),
        serialization_alias="Payload",
        gt=0,
    )
    status: Literal["on_road", "garage", "idle"] = "garage"
    driver_id: str | None = None
    route_name: str | None = None
    home_hub_id: str | None = Field(default=None, max_length=64)


class Truck(TruckCreate):
    """Fleet vehicle record with generated identifier."""

    id: str
    is_removed: bool = False


class TripCreate(BaseModel):
    """Validated fields for creating a trip."""

    model_config = ConfigDict(extra="forbid")

    driver_id: str = Field(min_length=1, max_length=64)
    truck_id: str = Field(min_length=1, max_length=64)
    source: str = Field(min_length=1, max_length=160)
    destination: str = Field(min_length=1, max_length=160)
    route_name: str = Field(min_length=1, max_length=120)
    status: Literal["planned", "in_progress", "completed", "cancelled"] = "planned"
    parcels_total: int = Field(ge=0)
    parcels_delivered: int = Field(default=0, ge=0)
    estimated_travel_time_minutes: float | None = Field(default=None, ge=0)
    estimated_fuel_consumption_liters: float | None = Field(default=None, ge=0)
    estimated_co2_emissions_kg: float | None = Field(default=None, ge=0)
    is_mock_estimate: bool = True
    tracking_code: str | None = Field(default=None, max_length=64)
    origin_facility_id: str | None = Field(default=None, max_length=64)
    destination_facility_id: str | None = Field(default=None, max_length=64)
    priority: Literal["low", "normal", "high"] = "normal"
    routing_mode: Literal["tiered", "direct"] = "tiered"

    @model_validator(mode="after")
    def delivered_does_not_exceed_total(self) -> "TripCreate":
        if self.parcels_delivered > self.parcels_total:
            raise ValueError("parcels_delivered cannot exceed parcels_total")
        return self


class Trip(TripCreate):
    """Trip progress record with generated identifier."""

    id: str


class FacilityCreate(BaseModel):
    """A logistics facility in West Bengal."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=160)
    code: str = Field(min_length=1, max_length=32)
    facility_type: Literal[
        "Fulfilment Centre",
        "Sort Centre",
        "Delivery Station",
        "Neighbourhood Partner Hub",
        "Micro-Fulfilment Centre",
        "Mother Hub",
        "Sub Hub",
    ]
    tier: Literal[1, 2, 3, 4, 5]
    district: str = Field(min_length=1, max_length=64)
    city: str = Field(min_length=1, max_length=64)
    address: str = Field(min_length=1, max_length=240)
    pincode: str = Field(pattern=r"^\d{6}$")
    latitude: float = Field(ge=-90, le=90)
    longitude: float = Field(ge=-180, le=180)
    status: Literal["active", "inactive"] = "active"


class Facility(FacilityCreate):
    """Facility record with generated identifier."""

    id: str


class DeliveryCreate(BaseModel):
    """Admin-created delivery with automatic facility and priority routing."""

    model_config = ConfigDict(extra="forbid")

    source: str = Field(min_length=1, max_length=160)
    destination: str = Field(min_length=1, max_length=160)
    parcels_total: int = Field(gt=0)
    priority: Literal["low", "normal", "high"] = "normal"
    driver_id: str | None = Field(default=None, max_length=64)
    truck_id: str | None = Field(default=None, max_length=64)


class JourneyEventCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    trip_id: str = Field(min_length=1, max_length=64)
    tracking_code: str = Field(min_length=1, max_length=64)
    facility_id: str | None = Field(default=None, max_length=64)
    tier: Literal[1, 2, 3, 4, 5]
    status: Literal[
        "received",
        "sorted",
        "dispatched",
        "at_delivery_station",
        "out_for_delivery",
        "delivered",
    ]
    location: str = Field(min_length=1, max_length=160)
    description: str = Field(min_length=1, max_length=500)


class JourneyEvent(JourneyEventCreate):
    id: int
    occurred_at: datetime


class TierRouteRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    origin_facility_id: str = Field(min_length=1, max_length=64)
    destination_facility_id: str = Field(min_length=1, max_length=64)
    destination_tier: Literal[3, 4, 5]
    preference: Literal["fastest", "greenest", "balanced"] = "balanced"


class TierRouteStep(BaseModel):
    tier: Literal[1, 2, 3, 4, 5]
    facility_id: str
    facility_name: str
    facility_type: str


class TierRoutePlan(BaseModel):
    origin_facility_id: str
    destination_facility_id: str
    preference: Literal["fastest", "greenest", "balanced"]
    steps: list[TierRouteStep]


class DashboardSummary(BaseModel):
    """Aggregate fleet counters for the control-room overview."""

    drivers_total: int
    drivers_on_duty: int
    trucks_total: int
    trucks_in_garage: int
    trucks_on_road: int
    trips_in_progress: int
    trips_completed: int
