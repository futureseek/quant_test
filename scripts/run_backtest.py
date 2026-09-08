"""按 JSON 任务配置运行回测并输出原始记录。"""

from __future__ import annotations

import argparse
import hashlib
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / "src"))

from quant.backtest import (  # noqa: E402
    BacktestEngine,
    BacktestJobConfig,
    BacktestRecordWriter,
    BacktestResult,
    HistoricalFeed,
)
from quant.core.trades import TRADING_CONTRACT_SCHEMA_VERSION  # noqa: E402
from quant.strategies import create_strategy  # noqa: E402


def run_backtest(config_path: Path) -> dict[str, Path]:
    """执行一轮配置化回测，并返回生成的原始记录路径。"""
    job = BacktestJobConfig.from_json(config_path)
    if job.execution.instrument is None:
        raise ValueError("回测任务必须包含 instrument 配置")
    if job.execution.instrument.symbol != job.data.symbol:
        raise ValueError("instrument.symbol 必须与 data.symbol 一致")
    strategy = create_strategy(job.strategy_name, job.strategy_parameters)
    feed = (
        HistoricalFeed.from_dataset(job.data)
        if job.data.is_dataset_bound
        else HistoricalFeed.from_selection(job.data)
    )
    result = BacktestEngine(feed, strategy, job.execution).run()
    writer = BacktestRecordWriter()
    paths = writer.write(
        result,
        job.output,
        symbol=job.data.symbol,
        interval=job.data.interval,
        feature_columns=strategy.feature_columns,
    )
    paths["run_manifest"] = writer.write_run_manifest(
        job.output,
        _run_manifest(job, config_path, feed, result),
    )
    return paths


def _run_manifest(
    job: BacktestJobConfig,
    config_path: Path,
    feed: HistoricalFeed,
    result: BacktestResult,
) -> dict[str, object]:
    """为回测输出生成供后续绩效更新使用的输入快照。"""
    instrument = job.execution.instrument
    if instrument is None:  # run_backtest 已保证，仅为类型完备。
        raise ValueError("回测任务必须包含 instrument 配置")
    final = result.final_portfolio
    return {
        "schema_version": 1,
        "artifact_type": "backtest_run",
        "contract_versions": {"trading": TRADING_CONTRACT_SCHEMA_VERSION},
        "created_at": _timestamp(datetime.now(UTC)),
        "run_id": job.output.run_id,
        "data": _data_manifest(job, feed),
        "instrument": {
            "symbol": instrument.symbol,
            "base_currency": instrument.base_currency,
            "quote_currency": instrument.quote_currency,
            "market_type": instrument.market_type.value,
            "contract_type": instrument.contract_type,
            "margin_asset": instrument.margin_asset,
            "schema_version": instrument.schema_version,
            "price_tick_size": _number(instrument.price_tick_size),
            "quantity_step": _number(instrument.quantity_step),
            "min_quantity": _number(instrument.min_quantity),
            "min_notional": _number(instrument.min_notional),
        },
        "strategy": {
            "name": job.strategy_name,
            "version": "1",
            "parameters": dict(job.strategy_parameters),
        },
        "execution": {
            "initial_cash": _number(job.execution.initial_cash),
            "taker_fee_rate": _number(job.execution.taker_fee_rate),
            "slippage_bps": _number(job.execution.slippage_bps),
        },
        "artifacts": {
            "funding_record": job.output.funding_record_filename,
            "account_summary": job.output.account_summary_filename,
        },
        "final_account": {
            "cash": _number(final.cash),
            "equity": _number(final.equity),
            "realized_pnl": _number(final.realized_pnl),
            "unrealized_pnl": _number(final.unrealized_pnl),
            "cumulative_fee": _number(final.cumulative_fee),
            "net_funding": _number(final.net_funding),
            "margin_used": _number(final.margin_used),
            "available_margin": _number(final.available_margin),
        },
        "risk": {
            "config_path": str(job.execution.risk_config_path),
            "config_sha256": _file_sha256(job.execution.risk_config_path),
        },
        "provenance": {
            "backtest_config_path": str(config_path),
            "backtest_config_sha256": _file_sha256(config_path),
        },
    }


def _data_manifest(job: BacktestJobConfig, feed: HistoricalFeed) -> dict[str, object]:
    data: dict[str, object] = {
        "source": "dataset" if feed.provenance is not None else "legacy",
        "symbol": job.data.symbol,
        "interval": job.data.interval,
        "start": _timestamp(job.data.start),
        "end": _timestamp(job.data.end),
        "warmup_bars": feed.warmup_bars,
    }
    provenance = feed.provenance
    if provenance is None:
        data["root"] = str(job.data.root)
        return data
    data.update(
        {
            "dataset_id": provenance.dataset_id,
            "manifest_path": provenance.manifest_path,
            "manifest_sha256": provenance.manifest_sha256,
            "universe_id": provenance.universe_id,
            "quality_report": {
                "path": provenance.quality_report_path,
                "sha256": provenance.quality_report_sha256,
                "status": "PASSED",
            },
            "coverage": {
                "start": provenance.coverage_start,
                "end": provenance.coverage_end,
            },
            "loaded_start": _timestamp(provenance.loaded_start),
            "loaded_end": _timestamp(provenance.loaded_end),
            "loaded_row_count": provenance.row_count,
            "derived_partitions": [
                {
                    "data_type": item.data_type,
                    "path": item.path,
                    "sha256": item.sha256,
                    "aggregation_path": item.aggregation_path,
                    "aggregation_sha256": item.aggregation_sha256,
                    "row_count": item.row_count,
                }
                for item in provenance.derived_partitions
            ],
        }
    )
    return data


def _timestamp(value: datetime) -> str:
    return value.isoformat().replace("+00:00", "Z")


def _number(value: Any) -> str:
    return f"{value:f}"


def _file_sha256(path: Path | None) -> str | None:
    if path is None:
        return None
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, default=PROJECT_ROOT / "configs" / "backtest.json")
    return parser.parse_args()


def main() -> int:
    paths = run_backtest(parse_args().config)
    for name, path in paths.items():
        print(f"{name}: {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
