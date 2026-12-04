"""PostgreSQL connection and initial fleet-data setup."""

import json
from datetime import datetime
from pathlib import Path
from typing import Any

from sqlalchemy import URL, create_engine, func, inspect, select, text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings
from app.db.models import (
    AddressRecord,
    Base,
    DriverRecord,
    FacilityRecord,
    JourneyEventRecord,
    MotherHubRecord,
    SubHubRecord,
    TripRecord,
    TruckRecord,
)
from app.repositories.store import DATA_DIRECTORY, FleetStore

MODEL_BY_COLLECTION = {
    "drivers": DriverRecord,
    "trucks": TruckRecord,
    "trips": TripRecord,
    "facilities": FacilityRecord,
    "journey_events": JourneyEventRecord,
}


def _read_demo_records(collection: str) -> list[dict[str, Any]]:
    path: Path = DATA_DIRECTORY / f"{collection}.json"
    with path.open(encoding="utf-8") as file:
        return json.load(file)


def _model_record(collection: str, record: dict[str, Any]) -> dict[str, Any]:
    model_record = record.copy()
    if collection == "journey_events" and isinstance(model_record.get("occurred_at"), str):
        model_record["occurred_at"] = datetime.fromisoformat(
            model_record["occurred_at"].replace("Z", "+00:00")
        ).replace(tzinfo=None)
    if collection == "trucks" and "Payload" in record:
        model_record = {
            key: value for key, value in record.items() if key != "Payload"
        }
        model_record["payload_kg"] = record["Payload"]
    return model_record


def _seed_empty_database(sessions: sessionmaker[Session]) -> None:
    with sessions.begin() as session:
        counts = {
            model: session.scalar(select(func.count()).select_from(model)) or 0
            for model in MODEL_BY_COLLECTION.values()
        }
        if any(counts.values()):
            return
        for collection, model in MODEL_BY_COLLECTION.items():
            session.add_all(
                model(**_model_record(collection, record))
                for record in _read_demo_records(collection)
            )


def seed_address_catalog(sessions: sessionmaker[Session]) -> int:
    """Insert catalogue addresses that are not in the database yet; returns how many."""
    with sessions.begin() as session:
        existing = set(session.scalars(select(AddressRecord.id)).all())
        missing = [
            AddressRecord(**record)
            for record in _read_demo_records("addresses")
            if record["id"] not in existing
        ]
        session.add_all(missing)
    return len(missing)


def seed_hub_fleet(
    sessions: sessionmaker[Session], add_missing: bool = True
) -> dict[str, int]:
    """Bring a database that predates hub fleets in line with the demo fleet.

    Only the seeded ids (DRV-/TRK-001...) are touched, and nothing is overwritten:
    missing seeded drivers and trucks are added, and a seeded row with no home hub
    gets its hub. Names, phones and the rest of an existing row stay as they are
    (`python -m scripts.update_seeded_fleet` refreshes those). Rows made in the app
    are never changed.
    """
    added = {"drivers": 0, "trucks": 0, "home_hub": 0}
    with sessions.begin() as session:
        # Rows still under the original "driver-demo-NN" ids need update_seeded_fleet first;
        # adding the renamed rows now would duplicate the fleet.
        if session.scalar(
            select(func.count()).select_from(DriverRecord).where(
                DriverRecord.id.like("driver-demo-%")
            )
        ):
            return added
        for collection, model in (("drivers", DriverRecord), ("trucks", TruckRecord)):
            for record in _read_demo_records(collection):
                row = session.get(model, record["id"])
                values = _model_record(collection, record)
                if row is None:
                    if add_missing:
                        session.add(model(**values))
                        added[collection] += 1
                elif row.home_hub_id is None and values.get("home_hub_id"):
                    row.home_hub_id = values["home_hub_id"]
                    added["home_hub"] += 1
    return added


def sync_order_trips(sessions: sessionmaker[Session]) -> int:
    """Create missing trips for orders that are already in transit."""
    from app.services.order_trips import backfill_order_trips

    with sessions.begin() as session:
        return backfill_order_trips(session)


def migrate_schema(engine: Engine, settings: Settings) -> None:
    """Create missing tables and seed them; used by the migration script and SQLite mode."""
    Base.metadata.create_all(engine)
    sessions = sessionmaker(bind=engine, expire_on_commit=False)
    if settings.postgres_seed_demo_data:
        _seed_empty_database(sessions)
    sync_hubs_from_facilities(sessions)
    seed_hub_fleet(sessions, settings.postgres_seed_demo_data)
    seed_address_catalog(sessions)
    sync_order_trips(sessions)


def connect_sqlite(settings: Settings) -> tuple[FleetStore, Engine]:
    """A self-contained local database file, created and seeded on first start.

    Meant for running the app on a computer without a PostgreSQL server.
    """
    path = Path(settings.sqlite_path)
    if not path.is_absolute():
        path = DATA_DIRECTORY.parents[1] / path
    path.parent.mkdir(parents=True, exist_ok=True)
    engine = create_engine(
        f"sqlite:///{path.as_posix()}", connect_args={"check_same_thread": False}
    )
    migrate_schema(engine, settings)
    return FleetStore(sessionmaker(bind=engine, expire_on_commit=False)), engine


def _haversine_km(first_lat: float, first_lon: float, second_lat: float, second_lon: float) -> float:
    import math

    lat1, lat2 = math.radians(first_lat), math.radians(second_lat)
    delta_lat = lat2 - lat1
    delta_lon = math.radians(second_lon - first_lon)
    arc = (
        math.sin(delta_lat / 2) ** 2
        + math.cos(lat1) * math.cos(lat2) * math.sin(delta_lon / 2) ** 2
    )
    return 12742 * math.asin(math.sqrt(min(1.0, arc)))


def sync_hubs_from_facilities(sessions: sessionmaker[Session]) -> None:
    """Preserve existing facilities while synchronizing their hub-tier records."""
    subhub_parent_by_facility_id = {
        "FAC-WB-101": "FAC-WB-001",
        "FAC-WB-102": "FAC-WB-001",
        "FAC-WB-103": "FAC-WB-001",
        "FAC-WB-201": "FAC-WB-002",
        "FAC-WB-202": "FAC-WB-002",
        "FAC-WB-203": "FAC-WB-002",
        "FAC-WB-301": "FAC-WB-003",
        "FAC-WB-302": "FAC-WB-003",
        "FAC-WB-303": "FAC-WB-003",
        "FAC-WB-401": "FAC-WB-004",
        "FAC-WB-402": "FAC-WB-004",
        "FAC-WB-501": "FAC-WB-005",
        "FAC-WB-502": "FAC-WB-005",
    }
    with sessions.begin() as session:
        facilities = session.scalars(select(FacilityRecord)).all()
        for facility in facilities:
            if facility.tier != 1:
                continue
            hub = session.scalar(
                select(MotherHubRecord).where(
                    MotherHubRecord.source_facility_id == facility.id
                )
            )
            if hub is None:
                hub = MotherHubRecord(
                    id=f"mother-{facility.id}",
                    source_facility_id=facility.id,
                    name=facility.name,
                    address=facility.address,
                    latitude=facility.latitude,
                    longitude=facility.longitude,
                    is_active=facility.status == "active",
                )
                session.add(hub)
            else:
                hub.name = facility.name
                hub.address = facility.address
                hub.latitude = facility.latitude
                hub.longitude = facility.longitude
                hub.is_active = facility.status == "active"

        session.flush()
        mothers = session.scalars(select(MotherHubRecord)).all()
        for facility in facilities:
            if facility.tier not in {3, 4, 5}:
                continue
            subhub = session.scalar(
                select(SubHubRecord).where(
                    SubHubRecord.source_facility_id == facility.id
                )
            )
            parent_source_id = subhub_parent_by_facility_id.get(facility.id)
            parent_id = next(
                (
                    hub for hub in mothers
                    if hub.source_facility_id == parent_source_id
                ),
                None,
            )
            if parent_id is None:
                parent_id = min(
                    mothers,
                    key=lambda hub: _haversine_km(
                        facility.latitude,
                        facility.longitude,
                        hub.latitude,
                        hub.longitude,
                    ),
                    default=None,
                )
            values = {
                "name": facility.name,
                "address": facility.address,
                "latitude": facility.latitude,
                "longitude": facility.longitude,
                "parent_mother_hub_id": parent_id.id if parent_id else None,
                "is_active": facility.status == "active",
            }
            if subhub is None:
                session.add(
                    SubHubRecord(
                        id=f"sub-{facility.id}",
                        source_facility_id=facility.id,
                        **values,
                    )
                )
            else:
                for key, value in values.items():
                    setattr(subhub, key, value)


def normalise_database_url(url: str) -> str:
    """Accept the URL forms hosts hand out (Render, Heroku, Neon: postgres://, postgresql://)."""
    url = url.strip()
    for prefix in ("postgres://", "postgresql://"):
        if url.startswith(prefix):
            return "postgresql+psycopg2://" + url[len(prefix):]
    return url


def postgres_engine(settings: Settings, migration: bool = False) -> Engine:
    """Create a pooled PostgreSQL engine from the selected connection URL."""
    url = (
        settings.migration_database_url
        if migration and settings.migration_database_url
        else settings.database_url
    )
    if url:
        url = normalise_database_url(url)
    else:
        url = URL.create(
            "postgresql+psycopg2",
            username=settings.postgres_user,
            password=settings.postgres_password,
            host=settings.postgres_host,
            port=settings.postgres_port,
            database=settings.postgres_database,
        )
    return create_engine(
        url,
        pool_pre_ping=True,
        pool_size=5,
        max_overflow=10,
        connect_args={"connect_timeout": 5},
    )


def connect_postgres(settings: Settings) -> tuple[FleetStore, Engine]:
    """Connect to a previously migrated PostgreSQL database."""
    engine = postgres_engine(settings)
    sessions = sessionmaker(bind=engine, expire_on_commit=False)
    try:
        with engine.connect() as connection:
            connection.execute(text("SELECT 1"))
        if settings.auto_migrate:
            from app.db.migrate import migrate_order_management

            migrate_order_management(engine, settings)
        required_tables = {
            "orders", "order_routes", "mother_hubs", "sub_hubs", "addresses"
        }
        missing_tables = required_tables - set(inspect(engine).get_table_names())
        if missing_tables:
            engine.dispose()
            raise RuntimeError(
                "PostgreSQL schema is not migrated. Run "
                "`python -m scripts.migrate_order_management` first, or set "
                "DB_AUTO_MIGRATE=true to migrate at startup."
            )
    except SQLAlchemyError as error:
        engine.dispose()
        raise RuntimeError(
            "Could not initialize PostgreSQL. Check that the database exists, "
            "the service is running, and DATABASE_URL is correct."
        ) from error
    # The runtime role may insert rows, so new catalogue addresses appear without a migration.
    seed_address_catalog(sessions)
    sync_order_trips(sessions)
    return FleetStore(sessions), engine
