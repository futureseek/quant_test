"""Deterministic UTC aggregation and native-kline comparison."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import tempfile
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import polars as pl

from quant.data.contracts import (
    INTERVAL_DURATIONS,
    MARK_PRICE_KLINE_CONTRACT,
    TRADE_KLINE_CONTRACT,
    StandardDataContract,
    dataframe_from_rows,
    validate_standard_frame,
)

TARGET_INTERVALS = frozenset({"5m", "15m", "1h"})
_IDENTITY_FIELDS = ("exchange", "market_type", "symbol")
_COMMON_COMPARISON_FIELDS = ("open_time", "open", "high", "low", "close")
_TRADE_COMPARISON_FIELDS = (
    "volume",
    "quote_volume",
    "trade_count",
    "taker_buy_base_volume",
    "taker_buy_quote_volume",
)


@dataclass(frozen=True, slots=True)
class AggregatedPartitionResult:
    """Published derived partition and its provenance summary."""

    path: Path
    metadata_path: Path
    row_count: int
    reused: bool


def _bucket(timestamp: datetime, duration: timedelta) -> datetime:
    epoch = int(timestamp.timestamp())
    seconds = int(duration.total_seconds())
    return datetime.fromtimestamp(epoch - epoch % seconds, tz=UTC)


def _source_contract(frame: pl.DataFrame) -> StandardDataContract:
    return TRADE_KLINE_CONTRACT if "volume" in frame.columns else MARK_PRICE_KLINE_CONTRACT


@dataclass(slots=True)
class IncrementalKlineAggregator:
    """Aggregate ordered 1m rows and emit only complete UTC buckets."""

    interval: str
    is_trade: bool
    _bucket_start: datetime | None = None
    _rows: list[dict[str, Any]] = field(default_factory=list)

    def __post_init__(self) -> None:
        if self.interval not in TARGET_INTERVALS:
            raise ValueError("target interval must be 5m, 15m or 1h")

    def add(self, row: dict[str, Any]) -> dict[str, object] | None:
        """Consume one row, returning the preceding complete bucket when closed."""
        timestamp = row["open_time"]
        start = _bucket(timestamp, INTERVAL_DURATIONS[self.interval])
        emitted = None
        if self._bucket_start is not None and start != self._bucket_start:
            emitted = self._finish()
            self._rows = []
        self._bucket_start = start
        self._rows.append(row)
        return emitted

    def flush(self) -> dict[str, object] | None:
        """Return the final bucket when complete."""
        result = self._finish()
        self._rows = []
        self._bucket_start = None
        return result

    def _finish(self) -> dict[str, object] | None:
        if self._bucket_start is None:
            return None
        duration = INTERVAL_DURATIONS[self.interval]
        expected = int(duration.total_seconds() // 60)
        expected_times = [
            self._bucket_start + timedelta(minutes=index) for index in range(expected)
        ]
        if [row["open_time"] for row in self._rows] != expected_times:
            return None
        first, last = self._rows[0], self._rows[-1]
        values: dict[str, object] = {
            **{name: first[name] for name in _IDENTITY_FIELDS},
            "interval": self.interval,
            "open_time": self._bucket_start,
            "close_time": self._bucket_start + duration,
            "open": first["open"],
            "high": max(row["high"] for row in self._rows),
            "low": min(row["low"] for row in self._rows),
            "close": last["close"],
        }
        if self.is_trade:
            for name in _TRADE_COMPARISON_FIELDS:
                values[name] = sum((row[name] for row in self._rows), 0)
        return values


def aggregate_kline_frame(frame: pl.DataFrame, *, interval: str) -> pl.DataFrame:
    """Aggregate a validated 1m frame using UTC natural boundaries."""
    if frame.height == 0:
        raise ValueError("source frame must be non-empty 1m data")
    contract = _source_contract(frame)
    validate_standard_frame(frame, contract)
    if set(frame["interval"].to_list()) != {"1m"}:
        raise ValueError("source frame must contain only 1m data")
    aggregator = IncrementalKlineAggregator(interval, contract is TRADE_KLINE_CONTRACT)
    rows: list[dict[str, object]] = []
    for source_row in frame.sort("open_time").to_dicts():
        emitted = aggregator.add(source_row)
        if emitted is not None:
            rows.append(emitted)
    final = aggregator.flush()
    if final is not None:
        rows.append(final)
    return dataframe_from_rows(rows, contract)


def compare_kline_frames(local: pl.DataFrame, native: pl.DataFrame) -> pl.DataFrame:
    """Return deterministic row/field differences between matching kline frames."""
    local_contract = _source_contract(local)
    native_contract = _source_contract(native)
    if local_contract is not native_contract:
        raise ValueError("local and native kline types differ")
    validate_standard_frame(local, local_contract)
    validate_standard_frame(native, native_contract)
    fields = list(_COMMON_COMPARISON_FIELDS)
    if local_contract is TRADE_KLINE_CONTRACT:
        fields.extend(_TRADE_COMPARISON_FIELDS)
    local_rows = {(row["symbol"], row["open_time"]): row for row in local.to_dicts()}
    native_rows = {(row["symbol"], row["open_time"]): row for row in native.to_dicts()}
    differences: list[dict[str, object]] = []
    for key in sorted(set(local_rows) | set(native_rows)):
        left, right = local_rows.get(key), native_rows.get(key)
        if left is None or right is None:
            differences.append(
                {
                    "symbol": key[0],
                    "open_time": key[1],
                    "field": "__row__",
                    "local": "missing" if left is None else "present",
                    "native": "missing" if right is None else "present",
                }
            )
            continue
        for name in fields:
            if left[name] != right[name]:
                differences.append(
                    {
                        "symbol": key[0],
                        "open_time": key[1],
                        "field": name,
                        "local": str(left[name]),
                        "native": str(right[name]),
                    }
                )
    return pl.DataFrame(
        differences,
        schema={
            "symbol": pl.String,
            "open_time": pl.Datetime("us", "UTC"),
            "field": pl.String,
            "local": pl.String,
            "native": pl.String,
        },
    )


def publish_aggregated_partition(
    *,
    destination: Path,
    frame: pl.DataFrame,
    source_path: Path,
    source_dataset_id: str,
) -> AggregatedPartitionResult:
    """Atomically publish or verify one reproducible derived partition."""
    source_sha256 = hashlib.sha256(source_path.read_bytes()).hexdigest()
    with tempfile.TemporaryDirectory() as temporary:
        candidate = Path(temporary) / "data.parquet"
        frame.write_parquet(candidate)
        output_bytes = candidate.read_bytes()
    output_sha256 = hashlib.sha256(output_bytes).hexdigest()
    metadata = {
        "schema_version": 1,
        "source_dataset_id": source_dataset_id,
        "source_path": source_path.as_posix(),
        "source_sha256": source_sha256,
        "output_sha256": output_sha256,
        "row_count": frame.height,
        "interval": frame["interval"][0] if frame.height else None,
        "complete_bars_only": True,
    }
    metadata_bytes = (json.dumps(metadata, sort_keys=True, separators=(",", ":")) + "\n").encode()
    output_path = destination / "data.parquet"
    metadata_path = destination / "aggregation.json"
    if destination.exists():
        if not output_path.is_file() or not metadata_path.is_file():
            raise ValueError(f"existing aggregate partition is incomplete: {destination}")
        if hashlib.sha256(output_path.read_bytes()).hexdigest() != output_sha256:
            raise ValueError(f"existing aggregate partition content differs: {destination}")
        if metadata_path.read_bytes() != metadata_bytes:
            raise ValueError(f"existing aggregate partition provenance differs: {destination}")
        return AggregatedPartitionResult(output_path, metadata_path, frame.height, True)
    destination.parent.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix=f".{destination.name}.staging-", dir=destination.parent))
    try:
        (staging / "data.parquet").write_bytes(output_bytes)
        (staging / "aggregation.json").write_bytes(metadata_bytes)
        os.replace(staging, destination)
    finally:
        if staging.exists():
            shutil.rmtree(staging)
    return AggregatedPartitionResult(output_path, metadata_path, frame.height, False)
