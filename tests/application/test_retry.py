import json
from dataclasses import asdict
from pathlib import Path
from types import SimpleNamespace

import pytest

from quant.application import (
    ApplicationResult,
    BacktestApplicationService,
    BacktestControlService,
    BacktestRunRequest,
    DataApplicationService,
    DataUpdateRequest,
    DataUpdateResult,
    JobRetryService,
    JobService,
    JobStatus,
    JobType,
    PerformanceApplicationService,
    PerformanceControlService,
    PerformanceUpdateRequest,
)


def _retry_service(tmp_path: Path, jobs: JobService) -> JobRetryService:
    result = DataUpdateResult(
        "sha256:" + "a" * 64,
        tmp_path / "manifest.json",
        tmp_path / "quality.json",
        tmp_path / "alias.json",
        4,
        100,
        0,
        False,
    )
    return JobRetryService(
        jobs=jobs,
        data=DataApplicationService(tmp_path / "data", updater=lambda request: result),
        backtest_control=BacktestControlService(
            data_root=tmp_path / "data",
            backtest_root=tmp_path / "backtests",
            risk_config_path=Path("configs/risk_usdm.json"),
        ),
        backtest=BacktestApplicationService(),
        performance_control=PerformanceControlService(
            backtest_root=tmp_path / "backtests", performance_root=tmp_path / "performance"
        ),
        performance=PerformanceApplicationService(),
    )


def test_retry_failed_data_job_preserves_parent_and_request(tmp_path: Path) -> None:
    jobs = JobService(tmp_path / "jobs")
    request = DataUpdateRequest("BTCUSDT", "2026-08", "btc-usdm-2026-08")
    parent = jobs.create(
        "parent",
        JobType.DATA,
        asdict(request),
        lambda: ApplicationResult("FAILED", None, {}, "DATA_FAILED", "temporary"),
    )

    child = _retry_service(tmp_path, jobs).retry(parent.job_id, "child")

    assert child.status is JobStatus.SUCCESS
    assert child.parent_job_id == "parent"
    assert child.request == parent.request
    assert jobs.load("parent") == parent


def test_retry_refuses_successful_parent(tmp_path: Path) -> None:
    jobs = JobService(tmp_path / "jobs")
    jobs.create("parent", JobType.DATA, {}, lambda: ApplicationResult("SUCCESS", None, {}))
    with pytest.raises(ValueError, match="FAILED"):
        _retry_service(tmp_path, jobs).retry("parent", "child")
    assert not jobs.directory("child").exists()


def test_retry_backtest_uses_new_config_and_parent_id(tmp_path: Path, monkeypatch) -> None:
    jobs = JobService(tmp_path / "jobs")
    request = BacktestRunRequest(
        dataset_id="sha256:" + "a" * 64,
        start="202608010100",
        end="202608012359",
        run_id="retry-run",
    )
    jobs.create(
        "parent",
        JobType.BACKTEST,
        asdict(request),
        lambda: ApplicationResult("FAILED", None, {}, "BACKTEST_FAILED", "temporary"),
    )
    service = _retry_service(tmp_path, jobs)
    monkeypatch.setattr(
        service._backtest_control,
        "preview",
        lambda value: SimpleNamespace(resolved_config={"output": {"run_id": value.run_id}}),
    )

    def runner(config: Path) -> dict[str, Path]:
        run_id = json.loads(config.read_text(encoding="utf-8"))["output"]["run_id"]
        manifest = tmp_path / "manifest.json"
        manifest.write_text(json.dumps({"run_id": run_id}), encoding="utf-8")
        return {"run_manifest": manifest}

    service._backtest = BacktestApplicationService(runner=runner)
    child = service.retry("parent", "child")
    assert child.status is JobStatus.SUCCESS
    assert child.parent_job_id == "parent"
    assert child.result_id == "retry-run"


def test_retry_performance_preserves_version_and_parent_id(tmp_path: Path, monkeypatch) -> None:
    jobs = JobService(tmp_path / "jobs")
    request = PerformanceUpdateRequest("retry-run", "1.0")
    jobs.create(
        "parent",
        JobType.PERFORMANCE,
        asdict(request),
        lambda: ApplicationResult("FAILED", None, {}, "PERFORMANCE_FAILED", "temporary"),
    )
    service = _retry_service(tmp_path, jobs)
    monkeypatch.setattr(
        service._performance_control,
        "preview",
        lambda value: SimpleNamespace(resolved_config={"run_id": value.run_id}),
    )
    monkeypatch.setattr(
        service._performance,
        "update",
        lambda value: ApplicationResult("SUCCESS", "retry-run", {}),
    )
    child = service.retry("parent", "child")
    assert child.status is JobStatus.SUCCESS
    assert child.parent_job_id == "parent"
    assert child.request == asdict(request)
