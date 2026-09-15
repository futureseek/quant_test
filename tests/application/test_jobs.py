from pathlib import Path

import pytest

from quant.application import (
    ApplicationResult,
    JobService,
    JobStatus,
    JobType,
)


def test_job_service_persists_lifecycle_and_result(tmp_path: Path) -> None:
    service = JobService(tmp_path / "jobs")
    record = service.create(
        "job-1",
        JobType.PERFORMANCE,
        {"config_path": "configs/performance.json"},
        lambda: ApplicationResult("SUCCESS", "run-1", {"summary": Path("summary.parquet")}),
    )
    assert record.status is JobStatus.SUCCESS
    assert service.load("job-1").result == {"summary": "summary.parquet"}
    assert (tmp_path / "jobs/job-1/request.json").is_file()
    assert (tmp_path / "jobs/job-1/status.json").is_file()


def test_job_service_persists_failed_result(tmp_path: Path) -> None:
    service = JobService(tmp_path / "jobs")
    record = service.create(
        "job-2",
        JobType.BACKTEST,
        {},
        lambda: ApplicationResult("FAILED", None, {}, "BAD_CONFIG", "invalid"),
    )
    assert record.status is JobStatus.FAILED
    assert record.error_code == "BAD_CONFIG"


def test_job_service_converts_handler_exception_to_failed(tmp_path: Path) -> None:
    service = JobService(tmp_path / "jobs")

    def fail() -> ApplicationResult:
        raise RuntimeError("boom")

    record = service.create("job-3", JobType.DATA, {}, fail)
    assert record.status is JobStatus.FAILED
    assert record.error_code == "JOB_FAILED"


def test_job_service_rejects_duplicate_id(tmp_path: Path) -> None:
    service = JobService(tmp_path / "jobs")
    service.create("job-1", JobType.DATA, {}, lambda: ApplicationResult("SUCCESS", None, {}))
    with pytest.raises(ValueError, match="already exists"):
        service.create("job-1", JobType.DATA, {}, lambda: ApplicationResult("SUCCESS", None, {}))
