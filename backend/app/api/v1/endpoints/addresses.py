"""Delivery-address suggestions for the customer order form."""

from fastapi import APIRouter, HTTPException, Query, Request

from app.schemas.orders import Address
from app.services.address_catalog import search_addresses

router = APIRouter(prefix="/api/addresses", tags=["orders and hubs"])


@router.get("", response_model=list[Address])
def suggest_addresses(
    request: Request,
    q: str = Query(default="", max_length=120, description="Partly typed address, e.g. 'Par'."),
    limit: int = Query(default=8, ge=1, le=50),
) -> list[Address]:
    """Catalogue addresses matching what the customer has typed so far, best match first.

    With an empty `q`, the whole catalogue is returned (up to `limit`).
    """
    records = request.app.state.fleet_store.list_records("addresses")
    if not q.strip():
        records = sorted(records, key=lambda record: record["name"])[:limit]
        return [Address.model_validate(record) for record in records]
    return [Address.model_validate(record) for record in search_addresses(records, q, limit)]


@router.get("/{address_id}", response_model=Address)
def get_address(address_id: str, request: Request) -> Address:
    record = next(
        (
            record
            for record in request.app.state.fleet_store.list_records("addresses")
            if record["id"] == address_id
        ),
        None,
    )
    if record is None:
        raise HTTPException(status_code=404, detail="Address not found.")
    return Address.model_validate(record)
