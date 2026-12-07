"""Async client for the Bundesagentur für Arbeit Jobsuche API."""

import asyncio
import base64
from collections.abc import Mapping
from types import TracebackType
from typing import Self

import httpx

from jobsuche_client.models import JobDetails, SearchResult

BASE_URL = "https://rest.arbeitsagentur.de/jobboerse/jobsuche-service"
API_KEY = "jobboerse-jobsuche"
SEARCH_PATH = "/pc/v6/jobs"
DETAILS_PATH = "/pc/v4/jobdetails/{encoded}"
MAX_PAGE_SIZE = 500
RETRY_STATUSES = frozenset({429, 500, 502, 503, 504})


class JobsucheError(Exception):
    """Raised for a non-2xx response, or when no response arrived at all.

    ``status_code`` is ``None`` in the second case; the httpx exception is
    then available as ``__cause__``.
    """

    def __init__(self, status_code: int | None, url: str) -> None:
        if status_code is None:
            message = f"No response from {url}"
        else:
            message = f"HTTP {status_code} for {url}"
        super().__init__(message)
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
        backoff_base: float = 0.5,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        if max_concurrency < 1:
            raise ValueError(f"max_concurrency must be >= 1, got {max_concurrency}")
        if max_retries < 0:
            raise ValueError(f"max_retries must be >= 0, got {max_retries}")
        if backoff_base < 0:
            raise ValueError(f"backoff_base must be >= 0, got {backoff_base}")
        self._max_retries = max_retries
        self._backoff_base = backoff_base
        self._semaphore = asyncio.Semaphore(max_concurrency)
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

        response = await self._request(SEARCH_PATH, params=params)
        return SearchResult.model_validate(response.json())

    async def details(self, reference_number: str) -> JobDetails:
        """Fetch one job via ``GET /pc/v4/jobdetails/{base64(refnr)}``."""
        if not reference_number.strip():
            raise ValueError("reference_number must not be empty")
        # Reference numbers contain only digits, "-" and capital letters. For these,
        # standard Base64 never produces "/" or "+", only "=" padding, which the BA
        # accepts (verified 27 Nov 2026).
        encoded = base64.b64encode(reference_number.encode("utf-8")).decode("ascii")
        response = await self._request(DETAILS_PATH.format(encoded=encoded))
        return JobDetails.model_validate(response.json())

    async def _request(
        self, path: str, params: Mapping[str, str | int] | None = None
    ) -> httpx.Response:
        """GET ``path`` with retries, backoff and the concurrency cap.

        Retries on ``RETRY_STATUSES`` and on any ``httpx.TransportError``.
        Raises ``JobsucheError`` for any other non-2xx response, for any other
        ``httpx.RequestError``, and when the last attempt still fails.
        """
        request = self._http.build_request("GET", path, params=params)
        url = str(request.url)
        last_exc: httpx.TransportError | None = None
        last_status: int | None = None
        for attempt in range(self._max_retries + 1):
            if attempt > 0:
                await asyncio.sleep(_backoff_delay(attempt - 1, self._backoff_base))
            try:
                # Hold a slot only while the request is in flight. If we held it
                # during the backoff sleep above, a burst of retrying calls could
                # occupy every slot while doing nothing and stall healthy calls.
                async with self._semaphore:
                    response = await self._http.send(request)
            except httpx.TransportError as exc:
                # Timeouts, connection errors, "server disconnected", ...
                last_exc = exc
                continue
            except httpx.RequestError as exc:
                # DecodingError, TooManyRedirects, ...: retrying will not help.
                raise JobsucheError(None, url) from exc
            if response.is_success:
                return response
            if response.status_code not in RETRY_STATUSES:
                raise JobsucheError(response.status_code, url)
            last_exc = None
            last_status = response.status_code
        if last_exc is not None:
            raise JobsucheError(None, url) from last_exc
        raise JobsucheError(last_status, url)


def _backoff_delay(retry_index: int, base: float) -> float:
    """Seconds to wait before retry number ``retry_index`` (0-based)."""
    # 2.0, not 2: typeshed types int ** int as Any (negative exponents give floats).
    return base * 2.0**retry_index
