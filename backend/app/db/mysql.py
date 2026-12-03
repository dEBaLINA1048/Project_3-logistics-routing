"""Deprecated compatibility module; use app.db.postgres for new code."""

from app.db.postgres import _seed_empty_database, connect_postgres


def connect_mysql(settings):
    return connect_postgres(settings)
