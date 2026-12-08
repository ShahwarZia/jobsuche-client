import logging
from collections.abc import Callable
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from jobsuche_client import JobsucheClient
from jobsuche_client.api import create_app

# Any: raw, untyped fixture JSON (see load_fixture in conftest.py).
Loader = Callable[[str], dict[str, Any]]
Handler = Callable[[httpx.Request], httpx.Response]

REFNR = "13645-283946-S"


def make_app(handler: Handler) -> tuple[FastAPI, list[httpx.Request]]:
    """App whose client records every BA request and answers via ``handler``."""
    requests: list[httpx.Request] = []

    def recording_handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return handler(request)

    def factory() -> JobsucheClient:
        return JobsucheClient(
            transport=httpx.MockTransport(recording_handler), backoff_base=0
        )

    return create_app(factory), requests


def respond(response: httpx.Response) -> Handler:
    """Handler that always returns ``response``."""

    def handler(request: httpx.Request) -> httpx.Response:
        return response

    return handler


# 1. Search


def test_search_maps_params_and_returns_english_keys(load_fixture: Loader) -> None:
    app, requests = make_app(
        respond(httpx.Response(200, json=load_fixture("search_v6_arbeit.json")))
    )
    with TestClient(app) as client:
        response = client.get(
            "/jobs", params={"what": "Python", "where": "Kiel", "radius_km": 25}
        )

    assert response.status_code == 200
    body = response.json()
    assert body["total"] == 27
    assert "maxErgebnisse" not in body
    assert len(body["jobs"]) == 27
    assert body["jobs"][0]["reference_number"] == REFNR
    assert "referenznummer" not in body["jobs"][0]

    assert len(requests) == 1
    params = dict(requests[0].url.params)
    assert params["was"] == "Python"
    assert params["wo"] == "Kiel"
    assert params["umkreis"] == "25"
    assert params["angebotsart"] == "1"


# 2. Empty search


def test_empty_search(load_fixture: Loader) -> None:
    app, _ = make_app(
        respond(httpx.Response(200, json=load_fixture("search_empty.json")))
    )
    with TestClient(app) as client:
        response = client.get("/jobs", params={"what": "nothing"})

    assert response.status_code == 200
    body = response.json()
    assert body["total"] == 0
    assert body["jobs"] == []


# 3. Query validation


@pytest.mark.parametrize("params", [{"page": 0}, {"size": 0}, {"size": 501}])
def test_invalid_paging_is_rejected_before_ba(
    params: dict[str, int], load_fixture: Loader
) -> None:
    app, requests = make_app(
        respond(httpx.Response(200, json=load_fixture("search_empty.json")))
    )
    with TestClient(app) as client:
        response = client.get("/jobs", params=params)

    assert response.status_code == 422
    assert requests == []


# 4. Details


def test_details_returns_english_keys(load_fixture: Loader) -> None:
    app, requests = make_app(
        respond(httpx.Response(200, json=load_fixture("details_v4.json")))
    )
    with TestClient(app) as client:
        response = client.get(f"/jobs/{REFNR}")

    assert response.status_code == 200
    body = response.json()
    assert body["reference_number"] == REFNR
    assert body["title"]
    assert "referenznummer" not in body
    assert "stellenangebotsTitel" not in body
    assert len(requests) == 1


# 5. Upstream errors


def test_ba_404_becomes_404() -> None:
    app, _ = make_app(respond(httpx.Response(404)))
    with TestClient(app) as client:
        response = client.get(f"/jobs/{REFNR}")

    assert response.status_code == 404
    assert response.json() == {"detail": "Job not found"}


def test_ba_503_becomes_502(caplog: pytest.LogCaptureFixture) -> None:
    app, requests = make_app(respond(httpx.Response(503)))
    with caplog.at_level(logging.WARNING, logger="jobsuche_client.api"):
        with TestClient(app) as client:
            response = client.get(f"/jobs/{REFNR}")

    assert response.status_code == 502
    assert response.json() == {"detail": "Jobsuche API request failed (HTTP 503)"}
    assert len(requests) == 4  # 1 attempt + 3 retries
    [record] = [r for r in caplog.records if r.name == "jobsuche_client.api"]
    assert record.levelno == logging.WARNING
    assert "HTTP 503 for https://rest.arbeitsagentur.de/" in record.getMessage()


def test_connect_timeout_becomes_502(caplog: pytest.LogCaptureFixture) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectTimeout("timed out", request=request)

    app, requests = make_app(handler)
    with caplog.at_level(logging.WARNING, logger="jobsuche_client.api"):
        with TestClient(app) as client:
            response = client.get("/jobs")

    assert response.status_code == 502
    assert response.json() == {"detail": "Jobsuche API did not respond"}
    assert len(requests) == 4
    [record] = [r for r in caplog.records if r.name == "jobsuche_client.api"]
    assert record.levelno == logging.WARNING
    assert "No response from https://rest.arbeitsagentur.de/" in record.getMessage()


@pytest.mark.parametrize(
    "response",
    [
        httpx.Response(200, json={"foo": 1}),
        httpx.Response(200, text="<html>not json</html>"),
    ],
    ids=["wrong-shape", "not-json"],
)
def test_bad_ba_data_becomes_502(response: httpx.Response) -> None:
    app, _ = make_app(respond(response))
    with TestClient(app) as client:
        result = client.get(f"/jobs/{REFNR}")

    assert result.status_code == 502
    assert result.json() == {"detail": "Unexpected response from the Jobsuche API"}


# 6. Client-side ValueError


def test_blank_reference_number_is_422() -> None:
    app, requests = make_app(respond(httpx.Response(500)))
    with TestClient(app) as client:
        response = client.get("/jobs/%20%20")

    assert response.status_code == 422
    assert response.json() == {"detail": "reference_number must not be empty"}
    assert requests == []


# 7. OpenAPI


def test_openapi_lists_endpoints() -> None:
    app, _ = make_app(respond(httpx.Response(500)))
    with TestClient(app) as client:
        response = client.get("/openapi.json")

    assert response.status_code == 200
    paths = response.json()["paths"]
    assert "/jobs" in paths
    assert "/jobs/{reference_number}" in paths
