"""Contract tests against the live BA Jobsuche API.

They detect when the BA changes its API. Because they hit the real API, they
check only stable properties (response shape and documented quirks), never
counts, titles or other live data.

Excluded from the default run. Run with: uv run pytest -m contract
"""

from collections.abc import Callable
from typing import Any

import httpx
import pytest

from jobsuche_client import JobsucheClient
from jobsuche_client.client import API_KEY, BASE_URL, SEARCH_PATH

pytestmark = [pytest.mark.contract, pytest.mark.anyio]

# Any: raw, untyped fixture JSON (see load_fixture in conftest.py).
Loader = Callable[[str], dict[str, Any]]

WHAT = "Entwickler"
WHERE = "Hamburg"
RADIUS_KM = 50


async def test_search_returns_regular_jobs() -> None:
    async with JobsucheClient() as client:
        result = await client.search(WHAT, WHERE, radius_km=RADIUS_KM, size=25)

    assert result.total > 0
    assert 1 <= len(result.jobs) <= 25
    offer_types = {job.offer_type for job in result.jobs}
    assert offer_types == {"ARBEIT"}, f"unexpected offer types: {offer_types}"


async def test_search_raw_shape_matches_fixture(load_fixture: Loader) -> None:
    params: dict[str, str | int] = {
        "was": WHAT,
        "wo": WHERE,
        "umkreis": RADIUS_KM,
        "angebotsart": 1,
        "size": 100,
    }
    async with httpx.AsyncClient(
        base_url=BASE_URL, headers={"X-API-Key": API_KEY}, timeout=10.0
    ) as http:
        response = await http.get(SEARCH_PATH, params=params)
    response.raise_for_status()
    # Any: this test checks the raw JSON shape, before any model validation.
    body: dict[str, Any] = response.json()

    top_level = {"maxErgebnisse", "page", "size", "ergebnisliste"}
    assert top_level <= body.keys(), (
        f"missing top-level keys: {top_level - body.keys()}"
    )
    live_postings: list[dict[str, Any]] = body["ergebnisliste"]
    assert live_postings, "live search returned no postings"

    fixture_postings: list[dict[str, Any]] = load_fixture("search_v6_arbeit.json")[
        "ergebnisliste"
    ]
    required = set.intersection(*(set(p) for p in fixture_postings))
    seen = set().union(*(set(p) for p in live_postings))
    missing = required - seen
    assert not missing, f"keys missing from all live postings: {sorted(missing)}"


async def test_empty_search() -> None:
    async with JobsucheClient() as client:
        result = await client.search("xqzvkeinjob", "Kiel")

    assert result.total == 0
    assert result.jobs == []


async def test_details_matches_search_items() -> None:
    async with JobsucheClient() as client:
        result = await client.search(WHAT, WHERE, radius_km=RADIUS_KM, size=3)
        assert len(result.jobs) == 3

        descriptions: list[str | None] = []
        for job in result.jobs:
            details = await client.details(job.reference_number)
            assert details.reference_number == job.reference_number
            assert details.title == job.title
            descriptions.append(details.description)

    assert any(d is not None for d in descriptions), (
        "no details had a description: was stellenangebotsBeschreibung renamed?"
    )
