from aerosentinel.ingestion.pipeline import ingest_observations
from aerosentinel.storage.repository import InMemoryRepository


def test_empty_batch_returns_empty_report_without_persisting():
    repo = InMemoryRepository()

    report = ingest_observations([], repo)

    assert report.accepted == 0
    assert report.rejected == []
    assert report.observations == []
    assert repo.regions() == []


def test_all_invalid_rows_are_rejected_without_persisting():
    repo = InMemoryRepository()
    raw = [
        {"region_id": "missing-fields"},
        None,
        {"region_id": "r1", "zone_id": "r1/z1"},
    ]

    report = ingest_observations(raw, repo)

    assert report.accepted == 0
    assert len(report.rejected) == len(raw)
    assert [item["index"] for item in report.rejected] == [0, 1, 2]
    assert report.observations == []
    assert repo.regions() == []


def test_rejected_row_reports_multiple_validation_errors():
    repo = InMemoryRepository()

    report = ingest_observations(
        [{"region_id": "r1"}],
        repo,
    )

    assert report.accepted == 0
    assert len(report.rejected) == 1

    reason = report.rejected[0]["reason"]
    assert isinstance(reason, str)
    assert "zone_id" in reason
    assert "timestamp" in reason
    assert "position" in reason
