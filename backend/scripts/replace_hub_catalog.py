"""Replace demo facility and PostgreSQL hub records with the approved WB catalog."""

from sqlalchemy import delete, select

from app.core.config import get_settings
from app.db.models import (
    FacilityRecord,
    MotherHubRecord,
    OrderRecord,
    SubHubRecord,
)
from app.db.postgres import (
    _read_demo_records,
    _model_record,
    postgres_engine,
    sync_hubs_from_facilities,
)
from sqlalchemy.orm import sessionmaker


def main() -> None:
    settings = get_settings()
    if settings.data_source != "postgres":
        raise RuntimeError("Hub catalog replacement requires DATA_SOURCE=postgres.")

    engine = postgres_engine(settings, migration=True)
    try:
        sessions = sessionmaker(bind=engine, expire_on_commit=False)
        with sessions.begin() as session:
            session.execute(delete(FacilityRecord))
            session.add_all(
                FacilityRecord(**_model_record("facilities", record))
                for record in _read_demo_records("facilities")
            )

        sync_hubs_from_facilities(sessions)

        with sessions.begin() as session:
            mothers = session.scalars(select(MotherHubRecord)).all()
            mothers = [hub for hub in mothers if hub.source_facility_id is not None]
            for order in session.scalars(select(OrderRecord)).all():
                nearest = min(
                    mothers,
                    key=lambda hub: (
                        (hub.latitude - order.customer_latitude) ** 2
                        + (hub.longitude - order.customer_longitude) ** 2
                    ),
                )
                order.mother_hub_id = nearest.id
                if order.route_type == "STANDARD":
                    subhubs = [
                        hub for hub in session.scalars(select(SubHubRecord)).all()
                        if hub.parent_mother_hub_id == nearest.id
                        and hub.source_facility_id is not None
                    ]
                    nearest_subhub = min(
                        subhubs,
                        key=lambda hub: (
                            (hub.latitude - order.customer_latitude) ** 2
                            + (hub.longitude - order.customer_longitude) ** 2
                        ),
                        default=None,
                    )
                    order.subhub_id = nearest_subhub.id if nearest_subhub else None
                else:
                    order.subhub_id = None

            session.execute(
                delete(SubHubRecord).where(
                    SubHubRecord.source_facility_id.is_(None)
                )
            )
            session.execute(
                delete(MotherHubRecord).where(
                    MotherHubRecord.source_facility_id.is_(None)
                )
            )
    finally:
        engine.dispose()

    print("Replaced the old facility catalog and recreated the 5 Mother / 13 Sub Hubs.")


if __name__ == "__main__":
    main()
