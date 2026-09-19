from pathlib import Path

from quant.application import (
    ApplicationResult,
    BacktestApplicationService,
    BacktestRequest,
    DataApplicationService,
    DataUpdateRequest,
    DataUpdateResult,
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


def test_data_service_rejects_invalid_request_before_execution() -> None:
    try:
        DataUpdateRequest("ETHUSDT", "2026-07", "eth-usdm-2026-07")
    except ValueError as error:
        assert "BTCUSDT" in str(error)
    else:
        raise AssertionError("invalid symbol was accepted")


def test_data_service_uses_typed_handler() -> None:
    output = DataUpdateResult(
        dataset_id="sha256:" + "a" * 64,
        manifest_path=Path("manifest.json"),
        quality_report_path=Path("quality.json"),
        alias_path=Path("alias.json"),
        partition_count=4,
        row_count=100,
        warning_count=0,
        reused=False,
    )
    service = DataApplicationService(updater=lambda request: output)
    result = service.run(DataUpdateRequest("BTCUSDT", "2026-07", "btc-usdm-2026-07"))
    assert result.success
    assert result.run_id == output.dataset_id
    assert result.artifacts["manifest"] == Path("manifest.json")
