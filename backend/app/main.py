"""FastAPI application entry point."""

import os
from contextlib import asynccontextmanager
from collections.abc import AsyncIterator

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.v1.router import api_router
from app.core.config import API_VERSION, APP_NAME, get_settings
from app.db.postgres import connect_postgres, connect_sqlite
from app.repositories.dispatch import DispatchStore
from app.repositories.store import FleetStore


@asynccontextmanager
async def lifespan(application: FastAPI) -> AsyncIterator[None]:
    """Connect to the configured data source for the application lifetime."""
    settings = get_settings()
    engine = None
    if settings.data_source == "postgres":
        application.state.fleet_store, engine = connect_postgres(settings)
    elif settings.data_source == "sqlite":
        application.state.fleet_store, engine = connect_sqlite(settings)
    else:
        application.state.fleet_store = FleetStore()
    application.state.dispatch = DispatchStore(application.state.fleet_store.sessions)
    try:
        yield
    finally:
        if engine is not None:
            engine.dispose()


app = FastAPI(
    title=APP_NAME,
    description=(
        "Backend API for Dynamic Route-Optimization & CO₂ Footprint "
        "Estimator for Fleet Logistics."
    ),
    version=API_VERSION,
    lifespan=lifespan,
)
# A deployed frontend lives on a different address from this API, so browsers need CORS.
# CORS_ORIGINS is a comma-separated list of allowed sites, e.g. https://my-app.vercel.app ("*" allows any).
app.add_middleware(
    CORSMiddleware,
    allow_origins=[o.strip().rstrip("/") for o in os.getenv("CORS_ORIGINS", "*").split(",") if o.strip()],
    allow_methods=["GET", "POST", "PATCH", "DELETE"],
    allow_headers=["Content-Type"],
)
app.include_router(api_router)
