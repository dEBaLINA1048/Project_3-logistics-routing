"""Request and response models for priority-routed customer orders."""

from datetime import datetime
import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

OrderPriority = Literal["NORMAL", "URGENT", "HIGH", "CRITICAL"]
OrderStatus = Literal["ASSIGNED", "IN_TRANSIT", "DELIVERED", "CANCELLED"]


class GeneratedOrderId(BaseModel):
    order_id: str


class OrderCreate(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    order_id: str = Field(min_length=1, max_length=40)
    customer_name: str = Field(min_length=1, max_length=120)
    mobile_number: str = Field(min_length=10, max_length=15)
    customer_address: str = Field(min_length=3, max_length=500)
    address_id: str | None = Field(default=None, max_length=32)
    osm_latitude: float | None = Field(default=None, ge=-90, le=90)
    osm_longitude: float | None = Field(default=None, ge=-180, le=180)
    osm_location_method: Literal["suggestion", "map_pin"] | None = None
    landmark: str | None = Field(default=None, max_length=200)
    priority: OrderPriority = "NORMAL"

    @field_validator("mobile_number")
    @classmethod
    def validate_mobile(cls, value: str) -> str:
        digits = re.sub(r"\D", "", value)
        if not 10 <= len(digits) <= 15:
            raise ValueError("mobile_number must contain 10 to 15 digits")
        return digits

    @field_validator("landmark")
    @classmethod
    def blank_landmark_is_none(cls, value: str | None) -> str | None:
        return value or None

    @model_validator(mode="after")
    def validate_osm_coordinates(self) -> "OrderCreate":
        if (self.osm_latitude is None) != (self.osm_longitude is None):
            raise ValueError("OSM latitude and longitude must be provided together")
        if self.address_id and self.osm_latitude is not None:
            raise ValueError("Choose either a catalogue address or an OpenStreetMap suggestion")
        if (self.osm_latitude is None) != (self.osm_location_method is None):
            raise ValueError("An OSM location method is required with selected coordinates")
        return self

class Address(BaseModel):
    """A catalogue address or a non-persisted OpenStreetMap suggestion."""

    id: str | None = None
    source: Literal["catalogue", "openstreetmap", "map_pin"] = "catalogue"
    name: str
    full_address: str
    locality: str = ""
    city: str = ""
    district: str = ""
    pincode: str = ""
    latitude: float | None = None
    longitude: float | None = None


class OrderStatusUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    order_status: OrderStatus


class HubResponse(BaseModel):
    id: str
    name: str
    address: str
    latitude: float
    longitude: float
    hub_type: str
    parent_mother_hub_id: str | None = None
    is_active: bool


class OrderQuoteRequest(BaseModel):
    """An order address for a price quote (no order is created)."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    customer_address: str = Field(min_length=3, max_length=500)
    address_id: str | None = Field(default=None, max_length=32)
    osm_latitude: float | None = Field(default=None, ge=-90, le=90)
    osm_longitude: float | None = Field(default=None, ge=-180, le=180)
    osm_location_method: Literal["suggestion", "map_pin"] | None = None
    landmark: str | None = Field(default=None, max_length=200)
    priority: OrderPriority = "NORMAL"

    @field_validator("landmark")
    @classmethod
    def blank_landmark_is_none(cls, value: str | None) -> str | None:
        return value or None

    @model_validator(mode="after")
    def validate_osm_coordinates(self) -> "OrderQuoteRequest":
        if (self.osm_latitude is None) != (self.osm_longitude is None):
            raise ValueError("OSM latitude and longitude must be provided together")
        return self


class OrderQuoteResponse(BaseModel):
    """The quoted delivery price for a located address (display only)."""

    mother_hub_name: str
    subhub_name: str | None
    route_distance_km: float
    estimated_travel_time_minutes: float
    delivery_charge: float
    priority_fee: float
    total_charge: float


class OrderResponse(BaseModel):
    id: int
    order_id: str
    customer_name: str
    mobile_number: str
    assigned_driver_id: str | None
    assigned_driver_name: str | None
    assigned_truck_id: str | None
    assigned_truck_registration_number: str | None
    assigned_truck_vehicle_type: str | None
    customer_address: str
    customer_latitude: float
    customer_longitude: float
    priority: OrderPriority
    mother_hub_id: str
    mother_hub_name: str
    mother_hub_distance_km: float
    subhub_id: str | None
    subhub_name: str | None
    route_type: Literal["STANDARD", "DIRECT"]
    route_distance_km: float
    estimated_travel_time_minutes: float
    route_coordinates: list[list[float]]
    route_options: list[dict[str, object]] = Field(default_factory=list)
    delivery_charge: float = 0
    priority_fee: float = 0
    total_charge: float = 0
    order_status: OrderStatus
    # The driver's trip for this order, created when the order is started (IN_TRANSIT).
    trip_id: str | None = None
    created_at: datetime
    updated_at: datetime


class RouteStop(BaseModel):
    hub_id: str | None = None
    name: str
    stop_type: Literal["MOTHER_HUB", "SUBHUB", "CUSTOMER"]
    latitude: float
    longitude: float


class OrderRouteResponse(BaseModel):
    order_id: str
    stops: list[RouteStop]
    geometry: list[list[float]]
    distance_km: float
    duration_minutes: float
    source: str
    route_options: list[dict[str, object]] = Field(default_factory=list)


class DirectionStep(BaseModel):
    instruction: str
    distance_m: int
    road: str | None = None
    leg: int = 0


class OrderDirectionsResponse(BaseModel):
    order_id: str
    available: bool
    steps: list[DirectionStep] = Field(default_factory=list)
    message: str | None = None
