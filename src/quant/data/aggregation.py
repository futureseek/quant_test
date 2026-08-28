"""Deterministic UTC aggregation of 1m USD-M klines."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import polars as pl

from quant.data.contracts import (
    INTERVAL_DURATIONS,
    MARK_PRICE_KLINE_CONTRACT,
    TRADE_KLINE_CONTRACT,
    dataframe_from_rows,
)


def _bucket(timestamp: datetime, duration: timedelta) -> datetime:
    epoch = int(timestamp.timestamp())
    seconds = int(duration.total_seconds())
    return datetime.fromtimestamp(epoch - epoch % seconds, tz=UTC)


def aggregate_kline_frame(frame: pl.DataFrame, *, interval: str) -> pl.DataFrame:
    """Aggregate a validated 1m frame using UTC natural boundaries."""
    if interval not in {"5m", "15m", "1h"}:
        raise ValueError("target interval must be 5m, 15m or 1h")
    if frame.height == 0 or frame["interval"][0] != "1m":
        raise ValueError("source frame must be non-empty 1m data")
    is_trade = "volume" in frame.columns
    rows: list[dict[str, object]] = []
    duration = INTERVAL_DURATIONS[interval]
    grouped: dict[datetime, list[dict[str, Any]]] = {}
    for row in frame.sort("open_time").to_dicts():
        grouped.setdefault(_bucket(row["open_time"], duration), []).append(row)
    expected = int(duration.total_seconds() // 60)
    for start, items in sorted(grouped.items()):
        times = [item["open_time"] for item in items]
        complete = len(items) == expected and all(
            right - left == timedelta(minutes=1) for left, right in zip(times, times[1:])
        )
        if not complete:
            continue
        values: dict[str, object] = {
            "exchange": items[0]["exchange"],
            "market_type": items[0]["market_type"],
            "symbol": items[0]["symbol"],
            "interval": interval,
            "open_time": start,
            "close_time": start + duration,
            "open": items[0]["open"],
            "high": max(item["high"] for item in items),
            "low": min(item["low"] for item in items),
            "close": items[-1]["close"],
        }
        if is_trade:
            for name in (
                "volume",
                "quote_volume",
                "trade_count",
                "taker_buy_base_volume",
                "taker_buy_quote_volume",
            ):
                values[name] = sum((item[name] for item in items), 0)
        rows.append(values)
    contract = TRADE_KLINE_CONTRACT if is_trade else MARK_PRICE_KLINE_CONTRACT
    return dataframe_from_rows(rows, contract)


def compare_kline_frames(local: pl.DataFrame, native: pl.DataFrame) -> pl.DataFrame:
    """Return row/field differences between local and native 5m frames."""
    keys = ["symbol", "open_time"]
    joined = local.join(native, on=keys, how="full", suffix="_native")
    fields = [
        name
        for name in local.columns
        if name not in {"exchange", "market_type", "interval", "close_time"}
    ]
    diffs: list[dict[str, object]] = []
    for row in joined.to_dicts():
        for field in fields:
            left, right = row.get(field), row.get(f"{field}_native")
            if left != right:
                diffs.append(
                    {
                        "open_time": row.get("open_time"),
                        "field": field,
                        "local": left,
                        "native": right,
                    }
                )
    return (
        pl.DataFrame(
            diffs,
            schema={
                "open_time": pl.Datetime("us", "UTC"),
                "field": pl.String,
                "local": pl.Object,
                "native": pl.Object,
            },
        )
        if diffs
        else pl.DataFrame({"open_time": [], "field": [], "local": [], "native": []})
    )
