import csv
import hashlib
import json
from pathlib import Path

import pytest

from quant.application import PerformanceControlService, PerformanceUpdateRequest


def _source(tmp_path: Path) -> tuple[PerformanceControlService, Path]:
    root = tmp_path / "backtests"
    run = root / "run-1"
    run.mkdir(parents=True)
    record = run / "traderecord.csv"
    with record.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=["trade_id"])
        writer.writeheader()
        writer.writerow({"trade_id": "t1"})
    manifest = {
        "run_id": "run-1",
        "status": "SUCCESS",
        "artifacts": {
            "traderecord": {
                "filename": "traderecord.csv",
                "sha256": hashlib.sha256(record.read_bytes()).hexdigest(),
                "byte_size": record.stat().st_size,
                "row_count": 1,
            }
        },
    }
    path = run / "run_manifest.json"
    path.write_text(json.dumps(manifest), encoding="utf-8")
    return PerformanceControlService(
        backtest_root=root, performance_root=tmp_path / "performance"
    ), path


def test_preview_binds_verified_source_and_is_read_only(tmp_path: Path) -> None:
    control, source = _source(tmp_path)
    preview = control.preview(PerformanceUpdateRequest("run-1"))

    assert preview.source_manifest_sha256 == hashlib.sha256(source.read_bytes()).hexdigest()
    assert preview.resolved_config["output"]["versioned_directory"] is True
    assert preview.output_directory == tmp_path / "performance/run-1/versions/1.0"
    assert not preview.output_directory.exists()


def test_preview_rejects_incomplete_source_and_duplicate_version(tmp_path: Path) -> None:
    control, source = _source(tmp_path)
    source.unlink()
    with pytest.raises(ValueError):
        control.preview(PerformanceUpdateRequest("run-1"))
    source.write_text('{"status":"SUCCESS"}', encoding="utf-8")
    with pytest.raises(ValueError):
        control.preview(PerformanceUpdateRequest("run-1"))

    control, _ = _source(tmp_path / "fresh")
    control.preview(PerformanceUpdateRequest("run-1"))
    directory = tmp_path / "fresh/performance/run-1/versions/1.0"
    directory.mkdir(parents=True)
    with pytest.raises(ValueError, match="已存在"):
        control.preview(PerformanceUpdateRequest("run-1"))
