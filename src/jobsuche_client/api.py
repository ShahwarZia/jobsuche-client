"""FastAPI wrapper around ``JobsucheClient``.

Requires the ``api`` extra (``uv sync --extra api``). Run it with ``fastapi dev``.
"""

import json
import logging
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from typing import Annotated

import pydantic
from fastapi import Depends, FastAPI, Query, Request
from fastapi.responses import JSONResponse

from jobsuche_client.client import MAX_PAGE_SIZE, JobsucheClient, JobsucheError
from jobsuche_client.models import JobDetails, SearchResult

logger = logging.getLogger(__name__)


def get_client(request: Request) -> JobsucheClient:
    """Return the shared client that the lifespan stored on ``app.state``."""
    client: JobsucheClient = request.app.state.client
    return client


ClientDep = Annotated[JobsucheClient, Depends(get_client)]


def create_app(
    client_factory: Callable[[], JobsucheClient] = JobsucheClient,
) -> FastAPI:
    """Build the app. One client is created at startup and closed at shutdown."""

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        async with client_factory() as client:
            app.state.client = client
            yield

    app = FastAPI(
        title="Jobsuche API",
        description=(
            "Search jobs from the Bundesagentur für Arbeit Jobsuche API, "
            "with English field names."
        ),
        lifespan=lifespan,
    )

    @app.get(
        "/jobs",
        response_model=SearchResult,
        summary="Search jobs",
        description="Search job offers by keyword, place and radius, page by page.",
    )
    async def search_jobs(
        client: ClientDep,
        what: Annotated[
            str | None, Query(description="Keyword, e.g. a job title.")
        ] = None,
        where: Annotated[str | None, Query(description="Place or postal code.")] = None,
        radius_km: Annotated[
            int | None, Query(description="Search radius around `where` in km.")
        ] = None,
        offer_type: Annotated[
            int, Query(description="Offer type; 1 means regular jobs.")
        ] = 1,
        page: Annotated[int, Query(ge=1, description="Page number, from 1.")] = 1,
        size: Annotated[
            int, Query(ge=1, le=MAX_PAGE_SIZE, description="Results per page.")
        ] = 25,
    ) -> SearchResult:
        return await client.search(
            what,
            where,
            radius_km=radius_km,
            offer_type=offer_type,
            page=page,
            size=size,
        )

    @app.get(
        "/jobs/{reference_number}",
        response_model=JobDetails,
        summary="Get job details",
        description="Fetch the full details of one job by its reference number.",
    )
    async def job_details(reference_number: str, client: ClientDep) -> JobDetails:
        return await client.details(reference_number)

    @app.exception_handler(JobsucheError)
    async def handle_jobsuche_error(
        request: Request, exc: JobsucheError
    ) -> JSONResponse:
        if exc.status_code == 404:
            return JSONResponse(status_code=404, content={"detail": "Job not found"})
        # The message contains the BA URL: log it, but keep it out of the response.
        logger.warning("Jobsuche API error: %s", exc)
        if exc.status_code is None:
            detail = "Jobsuche API did not respond"
        else:
            detail = f"Jobsuche API request failed (HTTP {exc.status_code})"
        return JSONResponse(status_code=502, content={"detail": detail})

    # ValidationError and JSONDecodeError subclass ValueError. Starlette picks the
    # most specific handler, so bad BA data gives 502 here, not 422 below.
    @app.exception_handler(pydantic.ValidationError)
    @app.exception_handler(json.JSONDecodeError)
    async def handle_bad_upstream_data(
        request: Request, exc: ValueError
    ) -> JSONResponse:
        logger.warning("Unexpected response from the Jobsuche API: %s", exc)
        return JSONResponse(
            status_code=502,
            content={"detail": "Unexpected response from the Jobsuche API"},
        )

    @app.exception_handler(ValueError)
    async def handle_value_error(request: Request, exc: ValueError) -> JSONResponse:
        return JSONResponse(status_code=422, content={"detail": str(exc)})

    return app


app = create_app()
