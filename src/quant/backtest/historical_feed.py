"""历史 OHLCV 数据的确定性回放。"""

from __future__ import annotations

from collections.abc import Iterable, Iterator
from datetime import UTC, datetime
from pathlib import Path

import polars as pl

from quant.backtest.config import BacktestDataSelection
from quant.core.events import Bar


class HistoricalFeed:
    """按闭合时间升序回放 Bar；首版仅支持单标的、单周期。"""

    def __init__(self, bars: Iterable[Bar]) -> None:
        self._bars = tuple(bars)
        if not self._bars:
            raise ValueError("历史数据不能为空")
        first = self._bars[0]
        if any(bar.symbol != first.symbol or bar.interval != first.interval for bar in self._bars):
            raise ValueError("Phase 1 仅支持单标的、单周期历史数据")
        if tuple(sorted(self._bars, key=lambda bar: bar.close_time)) != self._bars:
            raise ValueError("历史数据必须按 close_time 升序排列")
        close_times = [bar.close_time for bar in self._bars]
        if len(set(close_times)) != len(close_times):
            raise ValueError("历史数据不得包含重复 close_time")

    @property
    def symbol(self) -> str:
        """回放标的。"""
        return self._bars[0].symbol

    @property
    def interval(self) -> str:
        """回放周期。"""
        return self._bars[0].interval

    def __iter__(self) -> Iterator[Bar]:
        """从头回放，保证同一 Feed 可重复运行。"""
        return iter(self._bars)

    @classmethod
    def from_parquet(cls, path: Path) -> HistoricalFeed:
        """读取项目规范化 Parquet 文件并转换为 Bar。"""
        frame = pl.read_parquet(path).sort("open_time")
        required_columns = {
            "symbol",
            "interval",
            "open_time",
            "close_time",
            "open",
            "high",
            "low",
            "close",
            "volume",
        }
        missing_columns = required_columns.difference(frame.columns)
        if missing_columns:
            names = ", ".join(sorted(missing_columns))
            raise ValueError(f"Parquet 缺少必需字段：{names}")
        return cls(_bars_from_frame(frame))

    @classmethod
    def from_selection(cls, selection: BacktestDataSelection) -> HistoricalFeed:
        """按任务选择从本地分区读取、去重并按开盘时间过滤数据。"""
        pattern = f"{selection.symbol}/{_storage_interval(selection.interval)}/**/klines.parquet"
        parquet_paths = sorted(selection.root.glob(pattern))
        if not parquet_paths:
            raise ValueError(f"未找到 {selection.symbol} {selection.interval} 的历史数据")
        frame = pl.concat([pl.read_parquet(path) for path in parquet_paths]).filter(
            (pl.col("symbol") == selection.symbol)
            & (pl.col("interval") == selection.interval)
            & (pl.col("open_time") >= selection.start)
            & (pl.col("open_time") <= selection.end)
        )
        if frame.is_empty():
            raise ValueError("所选时间区间内没有历史数据")
        # 月度归档与日度更新可能重叠；对相同 open_time 仅保留一行。
        frame = frame.sort("open_time").unique(
            subset=["open_time"],
            keep="last",
            maintain_order=True,
        )
        return cls(_bars_from_frame(frame))


def _as_utc(value: object, field_name: str) -> datetime:
    """确认 Parquet 中的时间戳已规范为 UTC。"""
    if not isinstance(value, datetime):
        raise ValueError(f"{field_name} 必须是 datetime")
    if value.tzinfo is None:
        raise ValueError(f"{field_name} 必须带 UTC 时区")
    return value.astimezone(UTC)


def _bars_from_frame(frame: pl.DataFrame) -> Iterable[Bar]:
    return (
        Bar(
            symbol=row["symbol"],
            interval=row["interval"],
            open_time=_as_utc(row["open_time"], "open_time"),
            close_time=_as_utc(row["close_time"], "close_time"),
            open=row["open"],
            high=row["high"],
            low=row["low"],
            close=row["close"],
            volume=row["volume"],
        )
        for row in frame.iter_rows(named=True)
    )


def _storage_interval(interval: str) -> str:
    if interval.endswith("m") and interval[:-1].isdigit():
        return f"m{interval[:-1]}"
    if interval.endswith("h") and interval[:-1].isdigit():
        return f"h{interval[:-1]}"
    if interval.endswith("d") and interval[:-1].isdigit():
        return f"d{interval[:-1]}"
    return interval
