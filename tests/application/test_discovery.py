from __future__ import annotations

import csv
import hashlib
import json
from pathlib import Path
from types import SimpleNamespace

import polars as pl

from quant.application.discovery import ArtifactDiscoveryService


def _write_json(path: Path, payload: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload), encoding="utf-8")


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _write_backtest(root: Path, run_id: str, *, status: str = "SUCCESS") -> Path:
    directory = root / run_id
    directory.mkdir(parents=True)
    record = directory / "traderecord.csv"
    with record.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=["trade_id"])
        writer.writeheader()
        writer.writerow({"trade_id": "trade-1"})
    manifest = {
        "status": status,
        "run_id": run_id,
        "created_at": "2026-09-16T00:00:00Z",
        "data": {
            "dataset_id": "sha256:" + "a" * 64,
            "symbol": "BTCUSDT",
            "interval": "5m",
            "start": "2026-07-01T00:00:00Z",
            "end": "2026-07-31T23:55:00Z",
        },
        "strategy": {"name": "trend", "version": "1"},
        "artifacts": {
            "traderecord": {
                "filename": record.name,
                "sha256": _sha256(record),
                "byte_size": record.stat().st_size,
                "row_count": 1,
            }
        },
    }
    _write_json(directory / "run_manifest.json", manifest)
    return directory


def _summary_frame(run_id: str) -> pl.DataFrame:
    return pl.DataFrame(
        {
            "run_id": [run_id],
            "symbol": ["BTCUSDT"],
            "interval": ["5m"],
            "quote_currency": ["USDT"],
            "strategy_name": ["trend"],
            "strategy_parameters_json": ["{}"],
            "data_start": [None],
            "data_end": [None],
            "trade_count": [0],
            "closed_trade_count": [0],
            "open_trade_count": [0],
            "closed_net_pnl": [0.0],
            "win_rate": [None],
            "profit_factor": [None],
            "mean_return_rate": [None],
            "mean_holding_bars": [None],
            "take_profit_count": [0],
            "stop_loss_count": [0],
        }
    )


def _trade_frame(run_id: str) -> pl.DataFrame:
    return pl.DataFrame(
        schema={
            "run_id": pl.String,
            "trade_id": pl.String,
            "symbol": pl.String,
            "interval": pl.String,
            "position_side": pl.String,
            "status": pl.String,
            "entry_time": pl.Datetime(time_zone="UTC"),
            "entry_price": pl.Float64,
            "quantity": pl.Float64,
            "exit_time": pl.Datetime(time_zone="UTC"),
            "exit_price": pl.Float64,
            "total_fee": pl.Float64,
            "net_pnl": pl.Float64,
            "calculated_return_rate": pl.Float64,
            "result": pl.String,
            "holding_bars": pl.Int64,
            "holding_seconds": pl.Int64,
            "exit_reason": pl.String,
            "fill_assumption": pl.String,
        }
    )


def _write_performance(
    root: Path, backtest_root: Path, run_id: str, *, legacy: bool = False
) -> Path:
    directory = root / run_id
    directory.mkdir(parents=True)
    _summary_frame(run_id).write_parquet(directory / "performance_summary.parquet")
    _trade_frame(run_id).write_parquet(directory / "trade_performance.parquet")
    if not legacy:
        source_manifest = backtest_root / run_id / "run_manifest.json"
        manifest = {
            "artifact_type": "performance_update",
            "schema_version": 1,
            "run_id": run_id,
            "performance_version": "1.0",
            "source": {
                "run_id": run_id,
                "run_manifest_sha256": _sha256(source_manifest),
            },
            "output": {
                "summary_path": str(directory / "performance_summary.parquet"),
                "trade_path": str(directory / "trade_performance.parquet"),
            },
        }
        _write_json(directory / "manifest.json", manifest)
    return directory


def _service(tmp_path: Path) -> ArtifactDiscoveryService:
    return ArtifactDiscoveryService(
        data_root=tmp_path / "data",
        backtest_root=tmp_path / "backtests",
        performance_root=tmp_path / "performance",
    )


def test_discovers_verified_dataset_and_excludes_invalid_candidate(
    tmp_path: Path, monkeypatch
) -> None:
    valid = tmp_path / "data/metadata/datasets" / ("a" * 64)
    invalid = tmp_path / "data/metadata/datasets" / ("b" * 64)
    _write_json(valid / "manifest.json", {})
    _write_json(invalid / "manifest.json", {})

    def fake_load(*, data_root: Path, dataset_id: str):
        assert data_root == (tmp_path / "data").resolve()
        if dataset_id.endswith("b" * 64):
            raise ValueError("hash mismatch")
        manifest = SimpleNamespace(
            dataset_id=dataset_id,
            alias="btc-2026-07",
            symbol="BTCUSDT",
            interval="1m",
            month="2026-07",
            coverage={"start": "2026-07-01", "end": "2026-07-31"},
        )
        verification = SimpleNamespace(partition_count=4, row_count=100, warning_count=1)
        return SimpleNamespace(manifest=manifest, verification=verification)

    monkeypatch.setattr("quant.application.discovery.load_verified_dataset", fake_load)
    catalog = _service(tmp_path).discover()

    assert [item.alias for item in catalog.datasets] == ["btc-2026-07"]
    assert catalog.status.verified_dataset_count == 1
    assert [(item.artifact_type, item.reason) for item in catalog.invalid] == [
        ("dataset", "hash mismatch")
    ]


def test_discovers_successful_backtest_and_rejects_failed_missing_and_tampered(
    tmp_path: Path,
) -> None:
    valid = _write_backtest(tmp_path / "backtests", "valid")
    _write_backtest(tmp_path / "backtests", "failed", status="FAILED")
    (tmp_path / "backtests/missing").mkdir(parents=True)
    tampered = _write_backtest(tmp_path / "backtests", "tampered")
    (tampered / "traderecord.csv").write_text("changed", encoding="utf-8")

    catalog = _service(tmp_path).discover()

    assert [item.run_id for item in catalog.backtests] == [valid.name]
    assert catalog.status.successful_backtest_count == 1
    assert {item.candidate_id for item in catalog.invalid} == {"failed", "missing", "tampered"}


def test_discovers_verified_and_legacy_performance(tmp_path: Path) -> None:
    backtests = tmp_path / "backtests"
    performance = tmp_path / "performance"
    _write_backtest(backtests, "verified")
    _write_performance(performance, backtests, "verified")
    _write_performance(performance, backtests, "legacy", legacy=True)

    catalog = _service(tmp_path).discover()

    by_id = {item.run_id: item for item in catalog.performance_runs}
    assert by_id["verified"].verification_status == "VERIFIED"
    assert by_id["legacy"].verification_status == "LEGACY_UNVERIFIED"
    assert catalog.status.verified_performance_count == 1
    assert catalog.status.legacy_performance_count == 1


def test_rejects_performance_with_changed_source_or_mismatched_run_id(tmp_path: Path) -> None:
    backtests = tmp_path / "backtests"
    performance = tmp_path / "performance"
    source = _write_backtest(backtests, "changed")
    _write_performance(performance, backtests, "changed")
    manifest_path = source / "run_manifest.json"
    manifest_path.write_text(manifest_path.read_text() + "\n", encoding="utf-8")

    _write_backtest(backtests, "wrong-id")
    wrong = _write_performance(performance, backtests, "wrong-id")
    payload = json.loads((wrong / "manifest.json").read_text())
    payload["run_id"] = "other"
    _write_json(wrong / "manifest.json", payload)

    catalog = _service(tmp_path).discover()

    assert catalog.performance_runs == ()
    assert {
        item.candidate_id for item in catalog.invalid if item.artifact_type == "performance"
    } == {
        "changed",
        "wrong-id",
    }


def test_empty_roots_return_empty_catalog(tmp_path: Path) -> None:
    catalog = _service(tmp_path).discover()

    assert catalog.datasets == ()
    assert catalog.backtests == ()
    assert catalog.performance_runs == ()
    assert catalog.invalid == ()
    assert catalog.status.invalid_candidate_count == 0
