"""DATA_SOURCE parsing: tolerant of dashboard formatting, explicit when wrong."""

import pytest

from app.core.config import get_settings


@pytest.mark.parametrize(
    ("raw", "expected"),
    [('"demo"', "demo"), (" sqlite ", "sqlite"), ("SQLite3", "sqlite"), ("postgresql", "postgres"), ("", "postgres")],
)
def test_data_source_spellings(monkeypatch: pytest.MonkeyPatch, raw: str, expected: str) -> None:
    monkeypatch.setenv("DATA_SOURCE", raw)
    assert get_settings().data_source == expected


def test_unknown_data_source_names_the_value(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DATA_SOURCE", "mysql")
    with pytest.raises(ValueError, match="not 'mysql'.*sqlite"):
        get_settings()


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("postgres://u:p@dpg-abc-a/db", "postgresql+psycopg2://u:p@dpg-abc-a/db"),
        ("postgresql://u:p@host:5432/db?sslmode=require", "postgresql+psycopg2://u:p@host:5432/db?sslmode=require"),
        ("postgresql+psycopg2://u:p@127.0.0.1/db", "postgresql+psycopg2://u:p@127.0.0.1/db"),
    ],
)
def test_host_database_urls_are_accepted(url: str, expected: str) -> None:
    from app.db.postgres import normalise_database_url

    assert normalise_database_url(url) == expected


def test_auto_migrate_is_off_unless_asked(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("DB_AUTO_MIGRATE", raising=False)
    assert get_settings().auto_migrate is False
    monkeypatch.setenv("DB_AUTO_MIGRATE", "true")
    assert get_settings().auto_migrate is True
