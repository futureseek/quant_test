from pathlib import Path
from threading import Event, Thread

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
    assert (tmp_path / "jobs/job-1/resolved_config.json").is_file()
    assert (tmp_path / "jobs/job-1/result.json").is_file()
    assert (tmp_path / "jobs/job-1/stdout.log").is_file()
    assert (tmp_path / "jobs/job-1/stderr.log").is_file()
    stdout, stderr = service.read_logs("job-1")
    assert "CREATED" in stdout
    assert "VALIDATING" in stdout
    assert "RUNNING" in stdout
    assert "SUCCESS" in stdout
    assert stderr == ""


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


def test_job_service_rejects_matching_request_across_instances(tmp_path: Path) -> None:
    root = tmp_path / "jobs"
    running = Event()
    release = Event()
    result: list[JobStatus] = []

    def slow_handler() -> ApplicationResult:
        running.set()
        release.wait(timeout=5)
        return ApplicationResult("SUCCESS", "dataset-1", {})

    def run_first() -> None:
        record = JobService(root).create(
            "job-1",
            JobType.DATA,
            {"month": "2026-08"},
            slow_handler,
            request_key="data_update:BTCUSDT:2026-08",
        )
        result.append(record.status)

    thread = Thread(target=run_first)
    thread.start()
    assert running.wait(timeout=5)
    with pytest.raises(ValueError, match="already running"):
        JobService(root).create(
            "job-2",
            JobType.DATA,
            {"month": "2026-08"},
            lambda: ApplicationResult("SUCCESS", "dataset-1", {}),
            request_key="data_update:BTCUSDT:2026-08",
        )
    assert not (root / "job-2").exists()
    release.set()
    thread.join(timeout=5)
    assert result == [JobStatus.SUCCESS]


def test_request_lock_is_released_after_terminal_result(tmp_path: Path) -> None:
    service = JobService(tmp_path / "jobs")
    for job_id in ("job-1", "job-2"):
        record = service.create(
            job_id,
            JobType.DATA,
            {"month": "2026-08"},
            lambda: ApplicationResult("SUCCESS", "dataset-1", {}),
            request_key="data_update:BTCUSDT:2026-08",
        )
        assert record.status is JobStatus.SUCCESS
