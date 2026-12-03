"""West Bengal logistics facility endpoints."""

from fastapi import APIRouter, HTTPException, Request, status

from app.db.postgres import sync_hubs_from_facilities
from app.repositories.facilities import create_facility, list_facilities
from app.repositories.store import StoreNotWritableError
from app.schemas.fleet import Facility, FacilityCreate

router = APIRouter(prefix="/api/v1/facilities", tags=["facilities"])


@router.get("", response_model=list[Facility])
def get_facilities(request: Request) -> list[Facility]:
    return list_facilities(request.app.state.fleet_store)


@router.post("", response_model=Facility, status_code=status.HTTP_201_CREATED)
def post_facility(facility: FacilityCreate, request: Request) -> Facility:
    try:
        store = request.app.state.fleet_store
        created = create_facility(store, facility)
        if store.sessions is not None:
            sync_hubs_from_facilities(store.sessions)
        return created
    except StoreNotWritableError as error:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(error),
        ) from error
