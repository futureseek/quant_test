"""编排从回测交易记录到绩效 Parquet 的完整更新。"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

from quant.performance.calculator import calculate_summary_row, calculate_trade_performance
from quant.performance.config import PerformanceJobConfig
from quant.performance.contracts import METRICS_SPEC_VERSION
from quant.performance.daily import calculate_daily_equity
from quant.performance.diagnostics import calculate_diagnostics, read_rows
from quant.performance.loader import (
    file_sha256,
    load_run_artifact_paths,
    load_run_metadata,
    load_trade_records,
)
from quant.performance.writer import write_performance_artifacts


@dataclass(frozen=True, slots=True)
class PerformanceUpdateResult:
    """一次绩效更新生成的文件与交易计数。"""

    paths: dict[str, Path]
    trade_count: int
    closed_trade_count: int
    open_trade_count: int


def update_performance(config: PerformanceJobConfig) -> PerformanceUpdateResult:
    """更新一轮回测的可展示绩效数据。"""
    output_directory = config.output.run_directory(config.source.run_id)
    if output_directory.exists():
        raise FileExistsError(f"绩效版本已存在，拒绝覆盖：{output_directory}")
    metadata = load_run_metadata(
        config.source.run_manifest_path,
        expected_run_id=config.source.run_id,
    )
    artifact_paths = load_run_artifact_paths(
        config.source.run_manifest_path,
        expected_run_id=config.source.run_id,
    )
    raw_records = load_trade_records(config.source.trade_record_path, metadata)
    calculated_records = tuple(calculate_trade_performance(record) for record in raw_records)
    daily_rows = None
    if "kline" in artifact_paths:
        daily_rows = calculate_daily_equity(
            run_id=metadata.run_id,
            metadata=metadata,
            trades=calculated_records,
            kline_path=artifact_paths["kline"],
            funding_path=artifact_paths.get("fundingrecord"),
        )
    diagnostics_rows, attribution_rows = calculate_diagnostics(
        trades=calculated_records,
        intent_rows=read_rows(artifact_paths.get("intentrecord")),
        risk_rows=read_rows(artifact_paths.get("riskrecord")),
        order_rows=read_rows(artifact_paths.get("orderrecord")),
        fill_rows=read_rows(artifact_paths.get("fillrecord")),
        funding_rows=read_rows(artifact_paths.get("fundingrecord")),
    )
    generated_at = datetime.now(UTC)
    trade_hash = file_sha256(config.source.trade_record_path)
    summary_row = calculate_summary_row(
        calculated_records,
        metadata,
        source_type=config.source.source_type,
        generated_at=generated_at,
        source_traderecord_sha256=trade_hash,
        metrics_spec_version=METRICS_SPEC_VERSION,
        daily_equity_rows=daily_rows or (),
        turnover_notional=sum(
            (record.entry_notional + (record.exit_notional or 0) for record in calculated_records),
            Decimal("0"),
        ),
    )
    manifest = {
        "schema_version": 1,
        "artifact_type": "performance_update",
        "metrics_spec_version": METRICS_SPEC_VERSION,
        "performance_version": config.output.performance_version,
        "generated_at": generated_at.isoformat().replace("+00:00", "Z"),
        "run_id": metadata.run_id,
        "source": {
            "type": config.source.source_type,
            "traderecord_path": str(config.source.trade_record_path),
            "traderecord_sha256": trade_hash,
            "run_manifest_path": str(config.source.run_manifest_path),
            "run_manifest_sha256": metadata.manifest_sha256,
            "artifact_names": sorted(artifact_paths),
            "artifact_sha256": {
                name: file_sha256(path) for name, path in sorted(artifact_paths.items())
            },
        },
        "output": {
            "summary_path": str(output_directory / config.output.summary_filename),
            "trade_path": str(output_directory / config.output.trade_filename),
            "daily_equity_path": (
                str(output_directory / "daily_equity.parquet") if daily_rows is not None else None
            ),
            "attribution_path": str(output_directory / "attribution.parquet"),
            "diagnostics_path": str(output_directory / "diagnostics.parquet"),
        },
        "config": dict(config.raw_payload),
        "calculation_scope": {
            "closed_trades_for_pnl_and_rates": True,
            "open_trades_counted_but_excluded_from_pnl_and_rates": True,
            "account_equity_metrics_included": daily_rows is not None,
            "sampling_frequency": "daily" if daily_rows is not None else "trade_level",
        },
    }
    paths = write_performance_artifacts(
        output_directory=output_directory,
        summary_filename=config.output.summary_filename,
        trade_filename=config.output.trade_filename,
        manifest_filename=config.output.manifest_filename,
        summary_row=summary_row,
        trade_rows=[
            record.as_row(
                run_id=metadata.run_id,
                source_type=config.source.source_type,
                quote_currency=metadata.quote_currency,
            )
            for record in calculated_records
        ],
        manifest=manifest,
        daily_equity_rows=daily_rows,
        diagnostics_rows=diagnostics_rows,
        attribution_rows=attribution_rows,
    )
    return PerformanceUpdateResult(
        paths=paths,
        trade_count=len(calculated_records),
        closed_trade_count=sum(
            record.raw.status.value == "closed" for record in calculated_records
        ),
        open_trade_count=sum(record.raw.status.value == "open" for record in calculated_records),
    )
