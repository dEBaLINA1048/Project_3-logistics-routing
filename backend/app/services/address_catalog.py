"""Search and resolve delivery addresses against the backend's address catalogue.

Orders are only accepted for catalogue addresses, so every order has exact,
known coordinates and no customer address is sent to an outside geocoder.
"""

import re
from collections.abc import Iterable, Mapping
from typing import Any


class AddressNotFoundError(ValueError):
    """The typed address is not one of the catalogue addresses."""


def _normalise(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", text.casefold()).strip()


def _rank(record: Mapping[str, Any], query: str) -> int | None:
    """Lower is better; None means the record does not match the query."""
    name = _normalise(record["name"])
    full = _normalise(record["full_address"])
    if name == query:
        return 0
    if name.startswith(query):
        return 1
    if any(word.startswith(query) for word in name.split()):
        return 2
    if f" {query}" in f" {full}" or record["pincode"].startswith(query):
        return 3
    if query in full:
        return 4
    return None


def search_addresses(
    records: Iterable[Mapping[str, Any]], query: str, limit: int = 8
) -> list[dict[str, Any]]:
    """Catalogue entries matching a partly typed address, best match first.

    "Par" matches "Park Street" and "Park Circus" before addresses that only
    mention "Par" later on; a pincode prefix such as "7000" also matches.
    """
    needle = _normalise(query)
    if not needle:
        return []
    ranked = [
        (rank, record)
        for record in records
        if (rank := _rank(record, needle)) is not None
    ]
    ranked.sort(key=lambda item: (item[0], len(item[1]["name"]), item[1]["name"]))
    return [dict(record) for _, record in ranked[:limit]]


def resolve_address(
    records: Iterable[Mapping[str, Any]],
    text: str,
    address_id: str | None = None,
) -> dict[str, Any]:
    """Return the catalogue entry for an id, or for an exact name/full-address match."""
    records = list(records)
    if address_id:
        match = next((record for record in records if record["id"] == address_id), None)
        if match is None:
            raise AddressNotFoundError("Unknown address. Choose one of the suggested addresses.")
        return dict(match)
    needle = _normalise(text)
    for field in ("full_address", "name"):
        matches = [record for record in records if _normalise(record[field]) == needle]
        if len(matches) == 1:
            return dict(matches[0])
    raise AddressNotFoundError(
        "This address is not in the delivery area. Choose one of the suggested addresses."
    )
