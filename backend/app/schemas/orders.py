"""Request and response models for priority-routed customer orders."""

from datetime import datetime
import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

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
    # Id of the chosen catalogue address; when omitted, customer_address must match one exactly.
    address_id: str | None = Field(default=None, max_length=32)
    priority: OrderPriority = "NORMAL"

    @field_validator("mobile_number")
    @classmethod
    def validate_mobile(cls, value: str) -> str:
        digits = re.sub(r"\D", "", value)
        if not 10 <= len(digits) <= 15:
            raise ValueError("mobile_number must contain 10 to 15 digits")
        return digits


class Address(BaseModel):
    """One delivery address from the backend catalogue."""

    id: str
    name: str
    full_address: str
    locality: str
    city: str
    district: str
    pincode: str
    latitude: float
    longitude: float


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
