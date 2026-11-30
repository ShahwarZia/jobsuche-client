from collections.abc import Callable
from typing import Any

import httpx
import pytest

from jobsuche_client import JobDetails, JobsucheClient, JobsucheError, SearchResult

pytestmark = pytest.mark.anyio

# Any: raw, untyped fixture JSON (see load_fixture in conftest.py).
Loader = Callable[[str], dict[str, Any]]


def make_client(
    response: httpx.Response,
) -> tuple[JobsucheClient, list[httpx.Request]]:
    """Client whose transport records every request and returns ``response``."""
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return response

    return JobsucheClient(transport=httpx.MockTransport(handler)), requests


# 1. Request shape


async def test_search_sends_mapped_params(load_fixture: Loader) -> None:
    client, requests = make_client(
        httpx.Response(200, json=load_fixture("search_empty.json"))
    )
    async with client:
        await client.search(
            "Python", "Kiel", radius_km=25, offer_type=4, page=2, size=50
        )

    assert len(requests) == 1
    request = requests[0]
    assert request.method == "GET"
    assert request.url.host == "rest.arbeitsagentur.de"
    assert request.url.path == "/jobboerse/jobsuche-service/pc/v6/jobs"
    assert request.headers["X-API-Key"] == "jobboerse-jobsuche"
    assert dict(request.url.params) == {
        "was": "Python",
        "wo": "Kiel",
        "umkreis": "25",
        "angebotsart": "4",
        "page": "2",
        "size": "50",
    }


async def test_search_omits_none_params_and_defaults_offer_type(
    load_fixture: Loader,
) -> None:
    client, requests = make_client(
        httpx.Response(200, json=load_fixture("search_empty.json"))
    )
    async with client:
        await client.search()

    assert len(requests) == 1
    assert dict(requests[0].url.params) == {
        "angebotsart": "1",
        "page": "1",
        "size": "25",
    }


# 2. Parsing a full result


async def test_search_parses_fixture(load_fixture: Loader) -> None:
    raw = load_fixture("search_v6_arbeit.json")
    client, _ = make_client(httpx.Response(200, json=raw))
    async with client:
        result = await client.search("Python", "Kiel")

    assert result == SearchResult.model_validate(raw)
    assert result.total == raw["maxErgebnisse"]
    assert len(result.jobs) == len(raw["ergebnisliste"])


# 3. Empty result


async def test_search_empty_fixture(load_fixture: Loader) -> None:
    raw = load_fixture("search_empty.json")
    client, _ = make_client(httpx.Response(200, json=raw))
    async with client:
        result = await client.search("Nichts", "Kiel")

    assert result.total == raw["maxErgebnisse"]
    assert result.jobs == []


# 4. Error responses


async def test_search_404_raises() -> None:
    client, requests = make_client(httpx.Response(404, text="not found"))
    async with client:
        with pytest.raises(JobsucheError) as exc_info:
            await client.search("Python")

    assert len(requests) == 1
    assert exc_info.value.status_code == 404
    assert "/pc/v6/jobs" in exc_info.value.url


# 5. Argument validation


@pytest.mark.parametrize(
    ("page", "size"),
    [(0, 25), (1, 0), (1, 501)],
    ids=["page=0", "size=0", "size=501"],
)
async def test_search_invalid_paging_raises(page: int, size: int) -> None:
    client, requests = make_client(httpx.Response(200, json={}))
    async with client:
        with pytest.raises(ValueError):
            await client.search(page=page, size=size)

    assert requests == []


# 6. details()


async def test_details_request_path(load_fixture: Loader) -> None:
    client, requests = make_client(
        httpx.Response(200, json=load_fixture("details_v4.json"))
    )
    async with client:
        await client.details("13645-283946-S")

    assert len(requests) == 1
    request = requests[0]
    assert request.method == "GET"
    # Literal verified against the live API on 27 Nov 2026.
    assert (
        request.url.path
        == "/jobboerse/jobsuche-service/pc/v4/jobdetails/MTM2NDUtMjgzOTQ2LVM="
    )
    assert request.headers["X-API-Key"] == "jobboerse-jobsuche"


async def test_details_parses_fixture(load_fixture: Loader) -> None:
    raw = load_fixture("details_v4.json")
    client, _ = make_client(httpx.Response(200, json=raw))
    async with client:
        result = await client.details("13645-283946-S")

    assert result == JobDetails.model_validate(raw)
    assert result.description == raw["stellenangebotsBeschreibung"]


async def test_details_404_raises() -> None:
    client, requests = make_client(httpx.Response(404, text="not found"))
    async with client:
        with pytest.raises(JobsucheError) as exc_info:
            await client.details("13645-283946-S")

    assert len(requests) == 1
    assert exc_info.value.status_code == 404
    assert "/pc/v4/jobdetails/" in exc_info.value.url


@pytest.mark.parametrize("reference_number", ["", "   "], ids=["empty", "spaces"])
async def test_details_blank_reference_raises(reference_number: str) -> None:
    client, requests = make_client(httpx.Response(200, json={}))
    async with client:
        with pytest.raises(ValueError):
            await client.details(reference_number)

    assert requests == []
