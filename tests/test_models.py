import copy
import json
from datetime import date, datetime
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from jobsuche_client.models import (
    Address,
    JobBase,
    JobDetails,
    JobSummary,
    Location,
    SearchResult,
)


def test_empty_search_has_no_jobs() -> None:
    """An empty search response has no jobs."""
    data = {"maxErgebnisse": 0, "page": 1, "size": 5}
    result = SearchResult.model_validate(data)
    assert result.total == 0
    assert result.page == 1
    assert result.size == 5
    assert result.jobs == []


FIXTURES = Path(__file__).parent / "fixtures"


# Any: fixture files are raw, untyped JSON from the API; their shape is what
# the models under test validate, so no static type can describe it upfront.
def load_fixture(name: str) -> dict[str, Any]:
    """Load a JSON fixture file as a dict."""
    with (FIXTURES / name).open(encoding="utf-8") as f:
        data: dict[str, Any] = json.load(f)
    return data


# Any: see load_fixture.
@pytest.fixture
def search_raw() -> dict[str, Any]:
    return load_fixture("search_v6_arbeit.json")


@pytest.fixture
def search_result(search_raw: dict[str, Any]) -> SearchResult:
    return SearchResult.model_validate(search_raw)


# Any: see load_fixture.
@pytest.fixture
def job_raw(search_raw: dict[str, Any]) -> dict[str, Any]:
    job: dict[str, Any] = search_raw["ergebnisliste"][0]
    return job


# Any: see load_fixture.
@pytest.fixture
def details_raw() -> dict[str, Any]:
    return load_fixture("details_v4.json")


# 1. Search counts and core fields


def test_search_counts_match_fixture(
    search_raw: dict[str, Any], search_result: SearchResult
) -> None:
    assert search_result.total == search_raw["maxErgebnisse"]
    assert search_result.page == search_raw["page"]
    assert search_result.size == search_raw["size"]
    assert len(search_result.jobs) == len(search_raw["ergebnisliste"])


def test_search_job_core_fields(
    job_raw: dict[str, Any], search_result: SearchResult
) -> None:
    job = search_result.jobs[0]
    assert job.reference_number == job_raw["referenznummer"]
    assert job.title == job_raw["stellenangebotsTitel"]
    assert job.employer == job_raw["firma"]
    assert job.offer_type == job_raw["stellenangebotsart"]


# 2. Nested locations


def test_search_job_locations(
    job_raw: dict[str, Any], search_result: SearchResult
) -> None:
    job = search_result.jobs[0]
    raw_locations = job_raw["stellenlokationen"]
    assert len(job.locations) == len(raw_locations)

    location = job.locations[0]
    raw_location = raw_locations[0]
    raw_address = raw_location["adresse"]

    assert location.address is not None
    assert location.address.postal_code == raw_address.get("plz")
    assert location.address.city == raw_address.get("ort")
    assert location.address.street == raw_address.get("strasse")
    assert location.address.house_number == raw_address.get("hausnummer")
    assert location.address.region == raw_address.get("region")
    assert location.address.country == raw_address.get("land")
    assert location.latitude == raw_location["breite"]
    assert location.longitude == raw_location["laenge"]


# 3. AliasPath fields


def test_alias_path_dates(job_raw: dict[str, Any], search_result: SearchResult) -> None:
    job = search_result.jobs[0]

    assert isinstance(job.published_from, date)
    assert not isinstance(job.published_from, datetime)
    assert job.published_from == date.fromisoformat(
        job_raw["veroeffentlichungszeitraum"]["von"]
    )

    assert isinstance(job.start_date, date)
    assert not isinstance(job.start_date, datetime)
    assert job.start_date == date.fromisoformat(job_raw["eintrittszeitraum"]["von"])


# 4. Empty search fixture


def test_empty_search_fixture() -> None:
    raw = load_fixture("search_empty.json")
    assert "ergebnisliste" not in raw

    result = SearchResult.model_validate(raw)
    assert result.total == raw["maxErgebnisse"] == 0
    assert result.jobs == []


# 5. Job details


def test_details_fields(details_raw: dict[str, Any]) -> None:
    details = JobDetails.model_validate(details_raw)
    assert details.description == details_raw["stellenangebotsBeschreibung"]
    assert details.partner_name == details_raw["allianzpartnerName"]
    assert details.partner_url == details_raw["allianzpartnerUrl"]
    assert details.start_date == date.fromisoformat(
        details_raw["eintrittszeitraum"]["von"]
    )


# 6. Required field missing


def test_missing_reference_number_raises(job_raw: dict[str, Any]) -> None:
    data = copy.deepcopy(job_raw)
    del data["referenznummer"]

    with pytest.raises(ValidationError) as exc_info:
        JobSummary.model_validate(data)

    errors = exc_info.value.errors()
    assert any(
        e["loc"] == ("referenznummer",) and e["type"] == "missing" for e in errors
    )


# 7. Unknown keys


def test_unknown_keys_ignored(
    job_raw: dict[str, Any], details_raw: dict[str, Any]
) -> None:
    assert "chiffrenummer" in job_raw  # a real key the model does not define

    data = copy.deepcopy(job_raw)
    data["unbekanntesFeld"] = 1
    job = JobSummary.model_validate(data)

    assert job.model_extra is None
    dumped = job.model_dump()
    assert "unbekanntesFeld" not in dumped
    assert "chiffrenummer" not in dumped

    details = JobDetails.model_validate(details_raw)
    assert details.model_extra is None


# 8. model_dump uses English keys only


@pytest.mark.parametrize(
    ("model", "fixture_name"),
    [(JobSummary, "job_raw"), (JobDetails, "details_raw")],
)
def test_model_dump_has_english_keys_only(
    model: type[JobBase], fixture_name: str, request: pytest.FixtureRequest
) -> None:
    raw = request.getfixturevalue(fixture_name)
    dumped = model.model_validate(raw).model_dump()

    assert set(dumped) == set(model.model_fields)

    location = dumped["locations"][0]
    assert set(location) == set(Location.model_fields)
    assert set(location["address"]) == set(Address.model_fields)


# 9. Build with English field names


def test_build_with_english_names(job_raw: dict[str, Any]) -> None:
    raw_location = job_raw["stellenlokationen"][0]
    raw_address = raw_location["adresse"]
    published = date.fromisoformat(job_raw["veroeffentlichungszeitraum"]["von"])

    job = JobSummary(
        reference_number=job_raw["referenznummer"],
        title=job_raw["stellenangebotsTitel"],
        employer=job_raw["firma"],
        offer_type=job_raw["stellenangebotsart"],
        locations=[
            Location(
                address=Address(
                    postal_code=raw_address["plz"], city=raw_address["ort"]
                ),
                latitude=raw_location["breite"],
                longitude=raw_location["laenge"],
            )
        ],
        published_from=published,
    )

    assert job.reference_number == job_raw["referenznummer"]
    assert job.title == job_raw["stellenangebotsTitel"]
    assert job.employer == job_raw["firma"]
    assert job.offer_type == job_raw["stellenangebotsart"]
    assert job.published_from == published
    assert job.locations[0].address is not None
    assert job.locations[0].address.postal_code == raw_address["plz"]
    assert job.locations[0].address.city == raw_address["ort"]
    assert job.locations[0].latitude == raw_location["breite"]
    assert job.locations[0].longitude == raw_location["laenge"]

    result = SearchResult.model_validate(
        {"total": 1, "page": 1, "size": 1, "jobs": [job]}
    )
    assert result.total == 1
    assert result.jobs == [job]
