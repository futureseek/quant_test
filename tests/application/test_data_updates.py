from pathlib import Path
from types import SimpleNamespace

import pytest

from quant.application import DataUpdateRequest, UsdmDataUpdateService


def test_data_update_runs_controlled_stages_in_order(tmp_path: Path) -> None:
    calls: list[str] = []
    dataset_id = "sha256:" + "a" * 64

    def stage(name: str, result: object):
        def run(**kwargs):
            assert kwargs["data_root"] == tmp_path.resolve()
            if "symbol" in kwargs:
                assert kwargs["symbol"] == "BTCUSDT"
            calls.append(name)
            return result

        return run

    quality = SimpleNamespace(
        report=SimpleNamespace(status="PASSED", blocking_issue_count=0),
        path=tmp_path / "quality.json",
    )
    publication = SimpleNamespace(
        manifest=SimpleNamespace(dataset_id=dataset_id),
        alias_path=tmp_path / "alias.json",
        reused=False,
    )
    verification = SimpleNamespace(
        dataset_id=dataset_id,
        manifest_path=tmp_path / "manifest.json",
        partition_count=64,
        row_count=1000,
        warning_count=1,
    )
    service = UsdmDataUpdateService(
        tmp_path,
        downloader=stage("download", object()),
        standardizer=stage("standardize", object()),
        quality_validator=stage("quality", quality),
        publisher=stage("publish", publication),
        verifier=stage("verify", verification),
    )

    result = service.update(DataUpdateRequest("BTCUSDT", "2026-07", "btc-usdm-2026-07"))

    assert calls == ["download", "standardize", "quality", "publish", "verify"]
    assert result.dataset_id == dataset_id
    assert result.partition_count == 64


def test_data_update_stops_before_publish_when_quality_fails(tmp_path: Path) -> None:
    calls: list[str] = []

    def pass_stage(name: str):
        def run(**kwargs):
            calls.append(name)
            return object()

        return run

    def fail_quality(**kwargs):
        calls.append("quality")
        return SimpleNamespace(
            report=SimpleNamespace(status="FAILED", blocking_issue_count=2),
            path=tmp_path / "quality.json",
        )

    service = UsdmDataUpdateService(
        tmp_path,
        downloader=pass_stage("download"),
        standardizer=pass_stage("standardize"),
        quality_validator=fail_quality,
        publisher=pass_stage("publish"),
        verifier=pass_stage("verify"),
    )

    with pytest.raises(ValueError, match="拒绝发布"):
        service.update(DataUpdateRequest("BTCUSDT", "2026-07", "btc-usdm-2026-07"))
    assert calls == ["download", "standardize", "quality"]


@pytest.mark.parametrize("month", ["2026-7", "2026-13", "not-a-month"])
def test_data_update_rejects_invalid_month(month: str) -> None:
    with pytest.raises(ValueError, match="YYYY-MM"):
        DataUpdateRequest("BTCUSDT", month, "btc-usdm-month")


def test_preview_is_read_only_and_uses_fixed_paths(tmp_path: Path) -> None:
    data_root = tmp_path / "data"
    service = UsdmDataUpdateService(data_root)
    preview = service.preview(DataUpdateRequest("BTCUSDT", "2026-07", "btc-usdm-2026-07"))

    assert preview.market_type == "usdm_perpetual"
    assert preview.calendar_days == 31
    assert preview.raw_source_count == 5
    assert not data_root.exists()
