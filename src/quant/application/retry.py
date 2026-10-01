"""Explicit retry of a failed task through its original application boundary."""

from __future__ import annotations

from dataclasses import asdict
from pathlib import Path

from quant.application.backtest_runs import BacktestControlService, BacktestRunRequest
from quant.application.data_updates import DataUpdateRequest
from quant.application.jobs import JobRecord, JobService, JobStatus, JobType
from quant.application.performance_updates import (
    PerformanceControlService,
    PerformanceUpdateRequest,
)
from quant.application.services import (
    BacktestApplicationService,
    BacktestRequest,
    DataApplicationService,
    PerformanceApplicationService,
    PerformanceRequest,
)


class JobRetryService:
    def __init__(
        self,
        *,
        jobs: JobService,
        data: DataApplicationService,
        backtest_control: BacktestControlService,
        backtest: BacktestApplicationService,
        performance_control: PerformanceControlService,
        performance: PerformanceApplicationService,
    ) -> None:
        self._jobs = jobs
        self._data = data
        self._backtest_control = backtest_control
        self._backtest = backtest
        self._performance_control = performance_control
        self._performance = performance

    def retry(self, parent_job_id: str, new_job_id: str) -> JobRecord:
        parent = self._jobs.load(parent_job_id)
        if parent.status is not JobStatus.FAILED:
            raise ValueError("仅允许重试 FAILED 任务")
        if parent.job_type is JobType.DATA:
            data_request = DataUpdateRequest(**parent.request)
            self._data.preview(data_request)
            return self._jobs.create(
                new_job_id,
                JobType.DATA,
                asdict(data_request),
                lambda: self._data.run(data_request),
                parent_job_id=parent_job_id,
                resolved_config={
                    "schema_version": 1,
                    "exchange": "binance",
                    "market_type": "usdm_perpetual",
                    "interval": "1m",
                    **asdict(data_request),
                },
                request_key=f"data_update:{data_request.symbol}:{data_request.month}:{data_request.alias}:{data_request.universe_id}",
            )
        if parent.job_type is JobType.BACKTEST:
            backtest_request = BacktestRunRequest.from_payload(parent.request)
            backtest_preview = self._backtest_control.preview(backtest_request)
            config = self._jobs.directory(new_job_id) / "resolved_config.json"
            return self._jobs.create(
                new_job_id,
                JobType.BACKTEST,
                asdict(backtest_request),
                lambda: self._backtest.run(BacktestRequest(config)),
                parent_job_id=parent_job_id,
                resolved_config=backtest_preview.resolved_config,
                request_key=f"backtest:{backtest_request.run_id}",
            )
        performance_request = PerformanceUpdateRequest(**parent.request)
        performance_preview = self._performance_control.preview(performance_request)
        config = self._jobs.directory(new_job_id) / "resolved_config.json"
        return self._jobs.create(
            new_job_id,
            JobType.PERFORMANCE,
            asdict(performance_request),
            lambda: self._performance.update(PerformanceRequest(config)),
            parent_job_id=parent_job_id,
            resolved_config=performance_preview.resolved_config,
            request_key=f"performance:{performance_request.run_id}:{performance_request.performance_version}",
        )


def default_retry_service(project_root: Path, jobs: JobService) -> JobRetryService:
    root = project_root.resolve()
    return JobRetryService(
        jobs=jobs,
        data=DataApplicationService(root / "data"),
        backtest_control=BacktestControlService(
            data_root=root / "data",
            backtest_root=root / "reports/backtests",
            risk_config_path=root / "configs/risk_usdm.json",
        ),
        backtest=BacktestApplicationService(),
        performance_control=PerformanceControlService(
            backtest_root=root / "reports/backtests",
            performance_root=root / "reports/performance",
        ),
        performance=PerformanceApplicationService(),
    )
