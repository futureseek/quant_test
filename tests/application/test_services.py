from pathlib import Path

from quant.application import (
    ApplicationResult,
    BacktestApplicationService,
    BacktestRequest,
    DataApplicationService,
    DataRequest,
    PerformanceApplicationService,
    PerformanceRequest,
)


def test_backtest_service_returns_stable_result_dto(tmp_path: Path) -> None:
    manifest = tmp_path / "demo" / "run_manifest.json"
    manifest.parent.mkdir()
    manifest.write_text('{"run_id": "demo"}', encoding="utf-8")
    service = BacktestApplicationService(runner=lambda path: {"run_manifest": manifest})
    result = service.run(BacktestRequest(Path("configs/backtest.json")))
    assert isinstance(result, ApplicationResult)
    assert result.success
    assert result.run_id == "demo"


def test_performance_service_rejects_missing_config() -> None:
    result = PerformanceApplicationService().update(PerformanceRequest(Path("missing.json")))
    assert result.status == "FAILED"
    assert result.error_code == "INVALID_CONFIG"


def test_data_service_rejects_arbitrary_operation() -> None:
    result = DataApplicationService().run(DataRequest(operation="shell"))
    assert result.error_code == "INVALID_OPERATION"


def test_data_service_uses_typed_handler() -> None:
    service = DataApplicationService(lambda request: {"report": Path("report.json")})
    result = service.run(DataRequest(operation="validate"))
    assert result.success
    assert result.artifacts["report"] == Path("report.json")
