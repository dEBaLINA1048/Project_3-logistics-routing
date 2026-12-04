"""Delivery-address suggestions for the customer order form."""

from fastapi import APIRouter, HTTPException, Query, Request, status

from app.schemas.orders import Address
from app.services.address_catalog import search_addresses as search_catalogue
from app.services.geocoding import (
    AddressGeocodingError,
    GeocoderUnavailableError,
    reverse_openstreetmap,
    search_openstreetmap_places,
)

router = APIRouter(prefix="/api/addresses", tags=["orders and hubs"])


@router.get("", response_model=list[Address])
def suggest_addresses(
    request: Request,
    q: str = Query(default="", max_length=120, description="Partly typed address, e.g. 'Par'."),
    limit: int = Query(default=8, ge=1, le=50),
) -> list[Address]:
    """Suggest OpenStreetMap places for the typed address, with catalogue fallback.

    With an empty `q`, the whole catalogue is returned (up to `limit`).
    """
    records = request.app.state.fleet_store.list_records("addresses")
    if not q.strip():
        records = sorted(records, key=lambda record: record["name"])[:limit]
        return [Address.model_validate(record) for record in records]
    catalogue_matches = search_catalogue(records, q, limit)
    if len(q.strip()) < 2:
        return [Address.model_validate(record) for record in catalogue_matches]
    try:
        suggestions = search_openstreetmap_places(q.strip(), min(limit, 10))
    except GeocoderUnavailableError as error:
        if catalogue_matches:
            return [Address.model_validate(record) for record in catalogue_matches]
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(error),
        ) from error
    combined = suggestions + catalogue_matches
    unique: list[Address] = []
    seen: set[str] = set()
    for record in combined:
        address = Address.model_validate(record)
        key = address.full_address.casefold()
        if key not in seen:
            seen.add(key)
            unique.append(address)
        if len(unique) == limit:
            break
    return unique


@router.get("/reverse", response_model=Address)
def reverse_address(
    lat: float = Query(..., ge=-90, le=90, description="Latitude of the clicked map point."),
    lon: float = Query(..., ge=-180, le=180, description="Longitude of the clicked map point."),
) -> Address:
    """Fill the address box from a point clicked on the map (reverse geocoding)."""
    try:
        suggestion = reverse_openstreetmap(lat, lon)
    except AddressGeocodingError as error:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(error)) from error
    except GeocoderUnavailableError as error:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(error),
        ) from error
    return Address.model_validate(suggestion)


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
