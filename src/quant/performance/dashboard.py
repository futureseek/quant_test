"""供 Streamlit 页面读取绩效 Parquet 的只读查询接口。"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import cast

import polars as pl

SUMMARY_FILENAME = "performance_summary.parquet"
TRADE_FILENAME = "trade_performance.parquet"
DAILY_EQUITY_FILENAME = "daily_equity.parquet"

_SUMMARY_COLUMNS = frozenset(
    {
        "run_id",
        "symbol",
        "interval",
        "quote_currency",
        "strategy_name",
        "strategy_parameters_json",
        "data_start",
        "data_end",
        "trade_count",
        "closed_trade_count",
        "open_trade_count",
        "closed_net_pnl",
        "win_rate",
        "profit_factor",
        "mean_return_rate",
        "mean_holding_bars",
        "take_profit_count",
        "stop_loss_count",
    }
)

_TRADE_COLUMNS = frozenset(
    {
        "trade_id",
        "symbol",
        "interval",
        "position_side",
        "status",
        "entry_time",
        "entry_price",
        "quantity",
        "exit_time",
        "exit_price",
        "total_fee",
        "net_pnl",
        "calculated_return_rate",
        "result",
        "holding_bars",
        "holding_seconds",
        "exit_reason",
        "fill_assumption",
    }
)


@dataclass(frozen=True, slots=True)
class PerformanceRun:
    """一份可由看板展示的完整绩效运行产物。"""

    run_id: str
    summary_path: Path
    trade_path: Path
    daily_equity_path: Path | None = None


def discover_runs(root: Path) -> tuple[PerformanceRun, ...]:
    """找出同时拥有汇总和交易明细 Parquet 的运行目录，按 run_id 倒序排列。"""
    if not root.exists():
        return ()
    runs = []
    for summary_path in root.glob(f"*/{SUMMARY_FILENAME}"):
        trade_path = summary_path.parent / TRADE_FILENAME
        if trade_path.is_file():
            runs.append(
                PerformanceRun(
                    run_id=summary_path.parent.name,
                    summary_path=summary_path,
                    trade_path=trade_path,
                    daily_equity_path=(summary_path.parent / DAILY_EQUITY_FILENAME)
                    if (summary_path.parent / DAILY_EQUITY_FILENAME).is_file()
                    else None,
                )
            )
    return tuple(sorted(runs, key=lambda item: item.run_id, reverse=True))


def read_summary(run: PerformanceRun) -> dict[str, object]:
    """读取且校验一行汇总结果。"""
    frame = pl.read_parquet(run.summary_path)
    _require_columns(frame, _SUMMARY_COLUMNS, run.summary_path)
    if frame.height != 1:
        raise ValueError(f"绩效汇总必须恰好一行：{run.summary_path}")
    summary = frame.row(0, named=True)
    if summary["run_id"] != run.run_id:
        raise ValueError(f"绩效汇总 run_id 与目录不一致：{run.summary_path}")
    return cast(dict[str, object], summary)


def read_trades(
    run: PerformanceRun,
    *,
    statuses: tuple[str, ...] = (),
    sides: tuple[str, ...] = (),
    exit_reasons: tuple[str, ...] = (),
) -> pl.DataFrame:
    """读取逐笔交易并应用页面传入的精确筛选条件。"""
    frame = pl.read_parquet(run.trade_path)
    _require_columns(frame, _TRADE_COLUMNS, run.trade_path)
    if statuses:
        frame = frame.filter(pl.col("status").is_in(statuses))
    if sides:
        frame = frame.filter(pl.col("position_side").is_in(sides))
    if exit_reasons:
        frame = frame.filter(pl.col("exit_reason").is_in(exit_reasons))
    return frame.sort("entry_time")


def read_daily_equity(run: PerformanceRun) -> pl.DataFrame:
    """Read optional daily account equity produced by PERF-002."""
    if run.daily_equity_path is None:
        return pl.DataFrame()
    frame = pl.read_parquet(run.daily_equity_path)
    _require_columns(
        frame,
        frozenset({"date", "equity", "daily_return", "drawdown"}),
        run.daily_equity_path,
    )
    return frame.sort("date")


def filter_options(frame: pl.DataFrame, column: str) -> tuple[str, ...]:
    """返回非空的排序筛选值。"""
    values = frame.get_column(column).drop_nulls().unique().sort().to_list()
    return tuple(value for value in values if isinstance(value, str) and value)


def _require_columns(frame: pl.DataFrame, required: frozenset[str], path: Path) -> None:
    missing = required.difference(frame.columns)
    if missing:
        names = ", ".join(sorted(missing))
        raise ValueError(f"绩效 Parquet 字段缺失：{names}（{path}）")
