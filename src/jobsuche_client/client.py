"""Async client for the Bundesagentur für Arbeit Jobsuche API."""

import base64
from types import TracebackType
from typing import Self

import httpx

from jobsuche_client.models import JobDetails, SearchResult

BASE_URL = "https://rest.arbeitsagentur.de/jobboerse/jobsuche-service"
API_KEY = "jobboerse-jobsuche"
SEARCH_PATH = "/pc/v6/jobs"
DETAILS_PATH = "/pc/v4/jobdetails/{encoded}"
MAX_PAGE_SIZE = 500


class JobsucheError(Exception):
    """Raised for any non-2xx response from the API."""

    def __init__(self, status_code: int, url: str) -> None:
        super().__init__(f"HTTP {status_code} for {url}")
        self.status_code = status_code
        self.url = url


class JobsucheClient:
    """Typed async client. Use as ``async with JobsucheClient() as client``."""

    def __init__(
        self,
        *,
        timeout: float = 10.0,
        max_concurrency: int = 5,
        max_retries: int = 3,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        # Not used yet; retries and the concurrency cap come in a later step.
        self._max_concurrency = max_concurrency
        self._max_retries = max_retries
        self._http = httpx.AsyncClient(
            base_url=BASE_URL,
            headers={"X-API-Key": API_KEY},
            timeout=timeout,
            transport=transport,
        )

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        await self.aclose()

    async def aclose(self) -> None:
        """Close the underlying HTTP client."""
        await self._http.aclose()

    async def search(
        self,
        what: str | None = None,
        where: str | None = None,
        *,
        radius_km: int | None = None,
        offer_type: int = 1,
        page: int = 1,
        size: int = 25,
    ) -> SearchResult:
        """Search jobs via ``GET /pc/v6/jobs``."""
        if page < 1:
            raise ValueError(f"page must be >= 1, got {page}")
        if not 1 <= size <= MAX_PAGE_SIZE:
            raise ValueError(f"size must be between 1 and {MAX_PAGE_SIZE}, got {size}")

        candidates: dict[str, str | int | None] = {
            "was": what,
            "wo": where,
            "umkreis": radius_km,
            "angebotsart": offer_type,
            "page": page,
            "size": size,
        }
        params = {k: v for k, v in candidates.items() if v is not None}

        response = await self._http.get(SEARCH_PATH, params=params)
        _raise_for_status(response)
        return SearchResult.model_validate(response.json())

    async def details(self, reference_number: str) -> JobDetails:
        """Fetch one job via ``GET /pc/v4/jobdetails/{base64(refnr)}``."""
        if not reference_number.strip():
            raise ValueError("reference_number must not be empty")
        # Reference numbers contain only digits, "-" and capital letters. For these,
        # standard Base64 never produces "/" or "+", only "=" padding, which the BA
        # accepts (verified 27 Nov 2026).
        encoded = base64.b64encode(reference_number.encode("utf-8")).decode("ascii")
        response = await self._http.get(DETAILS_PATH.format(encoded=encoded))
        _raise_for_status(response)
        return JobDetails.model_validate(response.json())


def _raise_for_status(response: httpx.Response) -> None:
    """Raise JobsucheError for a non-2xx response, without reading the body."""
    if not response.is_success:
        raise JobsucheError(response.status_code, str(response.url))
