# jobsuche-client

Typed async Python client and FastAPI wrapper for the unofficial Bundesagentur für Arbeit Jobsuche API.

[![CI](https://github.com/ShahwarZia/jobsuche-client/actions/workflows/ci.yml/badge.svg)](https://github.com/ShahwarZia/jobsuche-client/actions/workflows/ci.yml)
[![Contract tests](https://github.com/ShahwarZia/jobsuche-client/actions/workflows/contract.yml/badge.svg)](https://github.com/ShahwarZia/jobsuche-client/actions/workflows/contract.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
![Coverage: 100 %](https://img.shields.io/badge/coverage-100%25-brightgreen.svg)

## Why

The Bundesagentur für Arbeit (BA) runs one of Germany's largest job boards. Its Jobsuche API is
public but unofficial and has quirks (see [Known API quirks](#known-api-quirks)). This package
is a typed, tested async client plus a small HTTP API, verified weekly against the live API.

## Demo

![Interactive /docs page of the HTTP API](docs/demo.png)

```bash
curl 'http://127.0.0.1:8000/jobs?what=Python&where=Kiel&radius_km=50'
```

Shortened response:

```json
{
  "total": 28,
  "page": 1,
  "size": 25,
  "jobs": [
    {
      "reference_number": "13645-283946-S",
      "title": "Softwareentwickler / Test Engineer C++ und Python (m/w/d)",
      "employer": "Cs2 ITEC",
      "offer_type": "ARBEIT",
      "main_occupation": "Ingenieur/in - Elektrotechnik",
      "locations": [
        {
          "address": { "postal_code": "24103", "city": "Kiel", "region": "SCHLESWIG_HOLSTEIN" },
          "latitude": 54.3230917,
          "longitude": 10.1317967
        }
      ],
      "published_from": "2026-11-06",
      "start_date": "2026-12-01"
    }
  ]
}
```

## Quickstart

No configuration or secrets needed: the BA's public API key is built in, so the repo has no
`.env.example`. Requires Python 3.14+.

### Library

Not on PyPI; install from GitHub with [uv](https://docs.astral.sh/uv/):

```bash
uv add git+https://github.com/ShahwarZia/jobsuche-client
```

```python
import asyncio

from jobsuche_client import JobsucheClient


async def main() -> None:
    async with JobsucheClient() as client:
        result = await client.search("Python", "Kiel", radius_km=50)
        print(f"{result.total} jobs found")
        job = result.jobs[0]
        print(job.reference_number, job.title, job.employer)

        details = await client.details(job.reference_number)
        print((details.description or "")[:200])


asyncio.run(main())
```

### HTTP API

```bash
git clone https://github.com/ShahwarZia/jobsuche-client.git
cd jobsuche-client
uv sync --all-extras
uv run fastapi dev
```

Open <http://127.0.0.1:8000/docs>. Endpoints: `GET /jobs` and `GET /jobs/{reference_number}`.

## Architecture

```mermaid
flowchart LR
    caller[HTTP caller] --> api["FastAPI<br/>api.py"]
    api --> client["JobsucheClient<br/>client.py<br/>retries, concurrency cap, error mapping"]
    client --> ba[(BA Jobsuche API)]
    models["models.py<br/>German keys → English"] -.-> client
    models -.-> api
```

- `src/jobsuche_client/client.py`: `JobsucheClient` (`search()`, `details()`), retries, backoff, concurrency cap, `JobsucheError`.
- `src/jobsuche_client/models.py`: Pydantic models (`SearchResult`, `JobSummary`, `JobDetails`, `Location`, `Address`) mapping German keys to English names.
- `src/jobsuche_client/api.py`: FastAPI app with two endpoints, shared client via lifespan, error handlers.
- `src/jobsuche_client/__init__.py`: public exports.

## Design decisions

- **`validation_alias`**: models read the German keys and serialize English names
  (`stellenangebotsTitel` → `title`). English names are also accepted as input.
- **Lenient models plus weekly contract tests**: optional fields default to `None`, unknown
  keys are ignored. Changes in the live API are caught by the contract tests, not by
  failing user requests.
- **Transport injection**: `JobsucheClient(transport=...)` accepts any `httpx.AsyncBaseTransport`,
  so unit tests use `httpx.MockTransport` with recorded fixtures.
- **Retries only for temporary failures**: HTTP 429/500/502/503/504 and transport errors
  (timeouts, connection errors). Bounded loop (`for attempt in range(max_retries + 1)`),
  exponential backoff (defaults: 3 retries, 0.5 s, 1 s, 2 s). Other errors fail immediately.
- **One shared client via lifespan**: the FastAPI app creates one `JobsucheClient` at startup,
  so the concurrency cap (default 5 requests in flight) covers all incoming requests.
- **One error type**: the client raises `JobsucheError` (with `status_code`). The API maps a
  BA 404 to 404 and other failures to 502, with a generic message; the BA URL is logged, not
  returned. Unexpected BA response data also gives 502.
- **One page per call**: `search()` returns a single page (`page`, `size`); no hidden
  auto-pagination.
- **FastAPI as an optional extra**: the library depends only on httpx and Pydantic; the HTTP
  API is in the `api` extra (`fastapi[standard]`).
- **GitHub Actions pinned by commit SHA**, with the version in a comment.

## Known API quirks

Verified against the live API on 27 Nov 2026.

- Search uses `GET /pc/v6/jobs`, details `GET /pc/v4/jobdetails/{base64(refnr)}`. Other
  versions return 403. The example in the bundesAPI docs still uses v4 for search.
- Every request needs the header `X-API-Key: jobboerse-jobsuche` (a public key).
- Reference numbers are Base64-encoded, with padding, in the URL path:
  `13645-283946-S` → `/pc/v4/jobdetails/MTM2NDUtMjgzOTQ2LVM=`.
- An empty search omits the `ergebnisliste` key entirely (the models default to `[]`).
- Without `angebotsart=1`, self-employment offers are mixed in. The request takes the number
  `1`; the response shows the text `ARBEIT`. The client defaults to `1`.
- Default page size is 25; `size=500` is accepted; higher is untested (the client caps at 500).
- Many fields are often missing (in a sample of 27 postings on 27 Nov 2026: salary range in 4,
  remote flag in 11), so the models treat "not stated" as `None`.
- No documented rate limits.

## Testing and quality

- 52 offline unit tests with recorded fixtures (`tests/fixtures/`) and `httpx.MockTransport`;
  they never hit the network.
- 100 % line and branch coverage, enforced in CI (`--cov-fail-under=100`).
- `mypy --strict` (with the Pydantic plugin) and ruff (lint and format).
- 4 contract tests (`pytest -m contract`) run weekly (Mondays) against the live API, and on
  demand. They are excluded from the default run.

```bash
uv sync --all-extras
uv run pytest                     # 52 unit tests
uv run pytest --cov=jobsuche_client --cov-branch --cov-report=term-missing
uv run mypy src tests
uv run ruff check
uv run ruff format --check
uv run pytest -m contract         # 4 contract tests, live API
```

## Development workflow

Built with Claude Code in plan mode. I reviewed every plan and diff before it was applied.
Project rules are in [CLAUDE.md](CLAUDE.md), for example: never edit fixtures to make a test
pass, run lint, type check and tests after every change, bounded retry loops only.

## Tech stack

Python 3.14, httpx, Pydantic v2, FastAPI, pytest, pytest-cov, mypy, ruff, uv, GitHub Actions.

## License

[MIT](LICENSE)

## Disclaimer

Unofficial. Not affiliated with or endorsed by the Bundesagentur für Arbeit.
