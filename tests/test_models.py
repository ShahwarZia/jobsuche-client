from jobsuche_client.models import SearchResult

def test_empty_search_has_no_jobs() -> None:
    """An empty search response has no jobs."""
    data = { "maxErgebnisse": 0, "page": 1, "size": 5 }
    result = SearchResult.model_validate(data)
    assert result.total == 0
    assert result.page == 1
    assert result.size == 5
    assert result.jobs == []