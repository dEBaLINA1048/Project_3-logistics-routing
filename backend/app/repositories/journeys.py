"""Package journey event data access."""

from datetime import datetime, timezone

from app.repositories.store import FleetStore
from app.schemas.fleet import JourneyEvent, JourneyEventCreate


def list_journey_events(
    store: FleetStore, trip_id: str | None = None, tracking_code: str | None = None
) -> list[JourneyEvent]:
    events = [
        JourneyEvent.model_validate(record)
        for record in store.list_records("journey_events")
    ]
    if trip_id:
        events = [event for event in events if event.trip_id == trip_id]
    if tracking_code:
        events = [event for event in events if event.tracking_code == tracking_code]
    return sorted(events, key=lambda event: event.occurred_at)


def create_journey_event(store: FleetStore, event: JourneyEventCreate) -> JourneyEvent:
    record = event.model_dump(mode="json")
    record["occurred_at"] = datetime.now(timezone.utc).replace(tzinfo=None)
    return JourneyEvent.model_validate(store.create_record("journey_events", record))
