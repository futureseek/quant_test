import json
from pathlib import Path

from quant.application import (
    ApplicationResult,
    JobCatalogService,
    JobService,
    JobStatus,
    JobType,
    duration_seconds,
)


def test_catalog_discovers_success_failure_and_corrupt_directory(tmp_path: Path) -> None:
    root = tmp_path / "jobs"
    assert JobCatalogService(root).discover().jobs == ()
    assert not root.exists()
    jobs = JobService(root)
    jobs.create(
        "success",
        JobType.DATA,
        {"month": "2026-08"},
        lambda: ApplicationResult("SUCCESS", "dataset", {}),
    )
    jobs.create(
        "failure",
        JobType.BACKTEST,
        {"run_id": "run"},
        lambda: ApplicationResult("FAILED", None, {}, "INVALID", "bad"),
    )
    (root / "broken").mkdir()
    (root / "broken/status.json").write_text("{bad", encoding="utf-8")
    (root / "request-lock-digest").mkdir()

    catalog = JobCatalogService(root).discover()
    assert {job.status for job in catalog.jobs} == {JobStatus.SUCCESS, JobStatus.FAILED}
    assert [problem.job_id for problem in catalog.invalid] == ["broken"]
    assert all(duration_seconds(job) is not None for job in catalog.jobs)
    assert JobCatalogService(root).discover() == catalog


def test_catalog_rejects_request_tampering_and_load_rejects_parent_path(tmp_path: Path) -> None:
    jobs = JobService(tmp_path / "jobs")
    jobs.create(
        "original",
        JobType.DATA,
        {"month": "2026-08"},
        lambda: ApplicationResult("SUCCESS", None, {}),
    )
    (tmp_path / "jobs/original/request.json").write_text(
        json.dumps({"month": "other"}), encoding="utf-8"
    )
    assert [item.job_id for item in JobCatalogService(tmp_path / "jobs").discover().invalid] == [
        "original"
    ]
    try:
        jobs.load("..")
    except ValueError:
        pass
    else:
        raise AssertionError("unsafe job_id accepted")
