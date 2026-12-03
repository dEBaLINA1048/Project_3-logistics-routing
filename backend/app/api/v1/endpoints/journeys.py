"""Package journey tracking endpoints."""

from fastapi import APIRouter, HTTPException, Request, status

from app.repositories.journeys import create_journey_event, list_journey_events
from app.repositories.store import StoreNotWritableError
from app.schemas.fleet import JourneyEvent, JourneyEventCreate

router = APIRouter(prefix="/api/v1", tags=["journeys"])


@router.get("/journeys", response_model=list[JourneyEvent])
def get_journey_events(
    request: Request,
    trip_id: str | None = None,
    tracking_code: str | None = None,
) -> list[JourneyEvent]:
    return list_journey_events(
        request.app.state.fleet_store,
        trip_id=trip_id,
        tracking_code=tracking_code,
    )


@router.post("/journeys", response_model=JourneyEvent, status_code=status.HTTP_201_CREATED)
def post_journey_event(event: JourneyEventCreate, request: Request) -> JourneyEvent:
    try:
        return create_journey_event(request.app.state.fleet_store, event)
    except StoreNotWritableError as error:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(error),
        ) from error
