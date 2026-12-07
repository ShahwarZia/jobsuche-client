import asyncio
from collections.abc import Callable
from typing import Any

import httpx
import pytest

from jobsuche_client import JobDetails, JobsucheClient, JobsucheError, SearchResult
from jobsuche_client.client import _backoff_delay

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


# 7. Retries and error wrapping

# An int is a status code to respond with; an exception class is raised.
Outcome = int | type[httpx.RequestError]


def make_sequence_client(
    outcomes: list[Outcome],
    load_fixture: Loader,
) -> tuple[JobsucheClient, list[httpx.Request], list[httpx.RequestError]]:
    """Client whose transport plays ``outcomes`` in order, one per request.

    A 200 returns the empty search fixture. Backoff is disabled.
    """
    requests: list[httpx.Request] = []
    raised: list[httpx.RequestError] = []
    remaining = list(outcomes)

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        outcome = remaining.pop(0)
        if isinstance(outcome, int):
            if outcome == 200:
                return httpx.Response(200, json=load_fixture("search_empty.json"))
            return httpx.Response(outcome)
        exc = outcome("simulated failure", request=request)
        raised.append(exc)
        raise exc

    client = JobsucheClient(transport=httpx.MockTransport(handler), backoff_base=0)
    return client, requests, raised


async def test_retries_503_then_succeeds(load_fixture: Loader) -> None:
    client, requests, _ = make_sequence_client([503, 503, 200], load_fixture)
    async with client:
        await client.search()

    assert len(requests) == 3


async def test_retries_429_then_succeeds(load_fixture: Loader) -> None:
    client, requests, _ = make_sequence_client([429, 200], load_fixture)
    async with client:
        await client.search()

    assert len(requests) == 2


async def test_503_every_attempt_raises(load_fixture: Loader) -> None:
    client, requests, _ = make_sequence_client([503] * 4, load_fixture)
    async with client:
        with pytest.raises(JobsucheError) as exc_info:
            await client.search()

    assert len(requests) == 4
    assert exc_info.value.status_code == 503


async def test_404_is_not_retried(load_fixture: Loader) -> None:
    client, requests, _ = make_sequence_client([404], load_fixture)
    async with client:
        with pytest.raises(JobsucheError) as exc_info:
            await client.search()

    assert len(requests) == 1
    assert exc_info.value.status_code == 404


async def test_timeout_every_attempt_raises(load_fixture: Loader) -> None:
    client, requests, raised = make_sequence_client(
        [httpx.ConnectTimeout] * 4, load_fixture
    )
    async with client:
        with pytest.raises(JobsucheError) as exc_info:
            await client.search()

    assert len(requests) == 4
    assert exc_info.value.status_code is None
    assert exc_info.value.__cause__ is raised[-1]
    assert str(exc_info.value).startswith("No response from ")


async def test_timeout_then_succeeds(load_fixture: Loader) -> None:
    client, requests, _ = make_sequence_client(
        [httpx.ConnectTimeout, 200], load_fixture
    )
    async with client:
        await client.search()

    assert len(requests) == 2


async def test_timeout_then_503_reports_last_status(load_fixture: Loader) -> None:
    client, requests, _ = make_sequence_client(
        [httpx.ConnectTimeout, 503, 503, 503], load_fixture
    )
    async with client:
        with pytest.raises(JobsucheError) as exc_info:
            await client.search()

    assert len(requests) == 4
    assert exc_info.value.status_code == 503


async def test_remote_protocol_error_then_succeeds(load_fixture: Loader) -> None:
    client, requests, _ = make_sequence_client(
        [httpx.RemoteProtocolError, 200], load_fixture
    )
    async with client:
        await client.search()

    assert len(requests) == 2


async def test_decoding_error_is_not_retried(load_fixture: Loader) -> None:
    client, requests, raised = make_sequence_client([httpx.DecodingError], load_fixture)
    async with client:
        with pytest.raises(JobsucheError) as exc_info:
            await client.search()

    assert len(requests) == 1
    assert exc_info.value.status_code is None
    assert exc_info.value.__cause__ is raised[0]


def test_backoff_delay() -> None:
    assert [_backoff_delay(i, 0.5) for i in range(3)] == [0.5, 1.0, 2.0]


# 8. Concurrency cap


async def test_concurrency_is_capped(load_fixture: Loader) -> None:
    raw = load_fixture("details_v4.json")
    in_flight = 0
    peak = 0
    count = 0

    async def handler(request: httpx.Request) -> httpx.Response:
        nonlocal in_flight, peak, count
        count += 1
        in_flight += 1
        peak = max(peak, in_flight)
        await asyncio.sleep(0.01)
        in_flight -= 1
        return httpx.Response(200, json=raw)

    client = JobsucheClient(
        transport=httpx.MockTransport(handler), max_concurrency=3, backoff_base=0
    )
    async with client:
        await asyncio.gather(*(client.details("13645-283946-S") for _ in range(10)))

    assert count == 10
    assert peak == 3


# 9. Constructor validation


@pytest.mark.parametrize(
    "build",
    [
        lambda: JobsucheClient(max_concurrency=0),
        lambda: JobsucheClient(max_retries=-1),
        lambda: JobsucheClient(backoff_base=-1),
    ],
    ids=["max_concurrency=0", "max_retries=-1", "backoff_base=-1"],
)
def test_constructor_rejects_invalid_values(
    build: Callable[[], JobsucheClient],
) -> None:
    with pytest.raises(ValueError):
        build()
