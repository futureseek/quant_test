"""Deterministic legacy and immutable-dataset historical replay."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

import polars as pl

from quant.backtest.config import BacktestDataSelection
from quant.core.events import Bar
from quant.data.contracts import (
    INTERVAL_DURATIONS,
    MARK_PRICE_KLINE_CONTRACT,
    TRADE_KLINE_CONTRACT,
    StandardDataType,
    validate_standard_frame,
)
from quant.data.dataset_manifest import DatasetManifest, load_verified_dataset

_SUPPORTED_FEED_INTERVALS = frozenset(INTERVAL_DURATIONS)


@dataclass(frozen=True, slots=True)
class FundingRateEvent:
    """One funding fact visible at its exact event time."""

    funding_time: datetime
    funding_rate: Decimal
    mark_price: Decimal
    rate_type: str


@dataclass(frozen=True, slots=True)
class InstrumentRulesSnapshot:
    """The verified instrument-rule snapshot bound into the Dataset."""

    observed_at: datetime
    status: str
    contract_type: str
    price_tick: Decimal
    quantity_step: Decimal
    min_quantity: Decimal
    min_notional: Decimal


@dataclass(frozen=True, slots=True)
class AlignedMarketData:
    """Per-bar USD-M facts aligned to the trade-kline decision clock."""

    trade_bar: Bar
    mark_price_bar: Bar
    funding_events: tuple[FundingRateEvent, ...]
    instrument: InstrumentRulesSnapshot


@dataclass(frozen=True, slots=True)
class DerivedPartitionReference:
    """One verified DATA-007 partition consumed by a Dataset-bound feed."""

    data_type: str
    path: str
    sha256: str
    aggregation_path: str
    aggregation_sha256: str
    row_count: int


@dataclass(frozen=True, slots=True)
class DatasetFeedProvenance:
    """Immutable data lineage needed by run_manifest.json."""

    dataset_id: str
    manifest_path: str
    manifest_sha256: str
    universe_id: str
    quality_report_path: str
    quality_report_sha256: str
    coverage_start: str
    coverage_end: str
    requested_start: datetime
    requested_end: datetime
    loaded_start: datetime
    loaded_end: datetime
    row_count: int
    derived_partitions: tuple[DerivedPartitionReference, ...]


class HistoricalFeed:
    """Replay one symbol/interval deterministically; optional leading bars are warmup."""

    def __init__(
        self,
        bars: Iterable[Bar],
        *,
        warmup_bars: int = 0,
        aligned_data: Iterable[AlignedMarketData] = (),
        provenance: DatasetFeedProvenance | None = None,
    ) -> None:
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
        if isinstance(warmup_bars, bool) or warmup_bars < 0 or warmup_bars >= len(self._bars):
            raise ValueError("warmup_bars 必须小于历史 Bar 总数的非负整数")
        self._warmup_bars = warmup_bars
        self._aligned_data = tuple(aligned_data)
        if self._aligned_data and (
            len(self._aligned_data) != len(self._bars)
            or tuple(item.trade_bar for item in self._aligned_data) != self._bars
        ):
            raise ValueError("对齐市场数据必须与历史 Bar 一一对应")
        self._provenance = provenance

    @property
    def symbol(self) -> str:
        """回放标的。"""
        return self._bars[0].symbol

    @property
    def interval(self) -> str:
        """回放周期。"""
        return self._bars[0].interval

    @property
    def warmup_bars(self) -> int:
        """Number of leading bars that update state but cannot trade."""
        return self._warmup_bars

    @property
    def aligned_data(self) -> tuple[AlignedMarketData, ...]:
        """Verified USD-M facts aligned to each replayed trade bar."""
        return self._aligned_data

    @property
    def provenance(self) -> DatasetFeedProvenance | None:
        """Dataset lineage, absent only for explicit legacy feeds."""
        return self._provenance

    def is_warmup_sequence(self, sequence: int) -> bool:
        """Return whether a one-based replay sequence is in warmup."""
        return sequence <= self._warmup_bars

    def __iter__(self) -> Iterator[Bar]:
        """从头回放，保证同一 Feed 可重复运行。"""
        return iter(self._bars)

    @classmethod
    def from_parquet(cls, path: Path) -> HistoricalFeed:
        """读取一个显式 legacy Parquet 文件并转换为 Bar。"""
        frame = pl.read_parquet(path).sort("open_time")
        _require_bar_columns(frame)
        return cls(_bars_from_frame(frame))

    @classmethod
    def from_selection(cls, selection: BacktestDataSelection) -> HistoricalFeed:
        """Explicit legacy directory scanning retained for the spot MVP."""
        if selection.root is None or selection.is_dataset_bound:
            raise ValueError("legacy HistoricalFeed 必须使用 root 数据选择")
        if selection.warmup_bars:
            raise ValueError("legacy HistoricalFeed 不支持 warmup_bars")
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
        frame = frame.sort("open_time").unique(
            subset=["open_time"],
            keep="last",
            maintain_order=True,
        )
        return cls(_bars_from_frame(frame))

    @classmethod
    def from_dataset(cls, selection: BacktestDataSelection) -> HistoricalFeed:
        """Load only artifacts cryptographically bound to one verified dataset_id."""
        if selection.data_root is None or selection.dataset_id is None:
            raise ValueError("Dataset HistoricalFeed 必须提供 data_root 和 dataset_id")
        if selection.interval not in _SUPPORTED_FEED_INTERVALS:
            raise ValueError("Dataset HistoricalFeed 仅支持 1m/5m/15m/1h")
        loaded = load_verified_dataset(
            data_root=selection.data_root,
            dataset_id=selection.dataset_id,
        )
        manifest = loaded.manifest
        if manifest.symbol != selection.symbol:
            raise ValueError("请求 symbol 与 Dataset Manifest 不一致")
        _require_requested_coverage(selection, manifest)
        trade_frame, trade_refs = _load_kline_frame(
            selection.data_root,
            manifest,
            StandardDataType.TRADE_KLINES,
            selection.interval,
        )
        mark_frame, mark_refs = _load_kline_frame(
            selection.data_root,
            manifest,
            StandardDataType.MARK_PRICE_KLINES,
            selection.interval,
        )
        selected_trade = _select_with_warmup(trade_frame, selection)
        bars = tuple(_bars_from_frame(selected_trade))
        aligned = _align_market_data(
            bars,
            mark_frame,
            _load_manifest_frame(selection.data_root, manifest, StandardDataType.FUNDING_RATES),
            _load_manifest_frame(selection.data_root, manifest, StandardDataType.INSTRUMENTS),
        )
        verification = loaded.verification
        provenance = DatasetFeedProvenance(
            dataset_id=manifest.dataset_id,
            manifest_path=verification.manifest_path.as_posix(),
            manifest_sha256=verification.manifest_sha256,
            universe_id=manifest.universe_id,
            quality_report_path=manifest.quality_report.path,
            quality_report_sha256=manifest.quality_report.sha256,
            coverage_start=manifest.coverage["start"],
            coverage_end=manifest.coverage["end"],
            requested_start=selection.start,
            requested_end=selection.end,
            loaded_start=bars[0].open_time,
            loaded_end=bars[-1].open_time,
            row_count=len(bars),
            derived_partitions=trade_refs + mark_refs,
        )
        return cls(
            bars,
            warmup_bars=selection.warmup_bars,
            aligned_data=aligned,
            provenance=provenance,
        )


def _load_kline_frame(
    data_root: Path,
    manifest: DatasetManifest,
    data_type: StandardDataType,
    interval: str,
) -> tuple[pl.DataFrame, tuple[DerivedPartitionReference, ...]]:
    if interval == "1m":
        return _load_manifest_frame(data_root, manifest, data_type), ()
    source_partitions = tuple(
        partition for partition in manifest.partitions if partition.data_type == data_type.value
    )
    if not source_partitions:
        raise ValueError(f"Dataset Manifest 缺少 {data_type.value}")
    target_name = (
        f"klines_{interval}"
        if data_type is StandardDataType.TRADE_KLINES
        else f"mark_price_klines_{interval}"
    )
    contract = (
        TRADE_KLINE_CONTRACT
        if data_type is StandardDataType.TRADE_KLINES
        else MARK_PRICE_KLINE_CONTRACT
    )
    frames: list[pl.DataFrame] = []
    references: list[DerivedPartitionReference] = []
    for partition in source_partitions:
        source_path = _resolve_manifest_path(data_root, partition.path)
        event_date = datetime.fromisoformat(partition.min_event_time).astimezone(UTC)
        destination = (
            data_root
            / "processed/binance/usdm"
            / target_name
            / manifest.symbol
            / f"{event_date.year:04d}"
            / f"{event_date.month:02d}"
            / f"{event_date.day:02d}"
        )
        output_path = destination / "data.parquet"
        aggregation_path = destination / "aggregation.json"
        metadata = _read_json(aggregation_path, "aggregation.json")
        if metadata.get("schema_version") != 1:
            raise ValueError(f"聚合来源摘要版本无效：{aggregation_path}")
        declared_source = metadata.get("source_path")
        if not isinstance(declared_source, str):
            raise ValueError(f"聚合来源路径无效：{aggregation_path}")
        if (
            metadata.get("source_dataset_id") != manifest.dataset_id
            or _resolve_declared_source(data_root, declared_source) != source_path.resolve()
            or metadata.get("source_sha256") != partition.sha256
            or metadata.get("complete_bars_only") is not True
            or metadata.get("interval") != interval
        ):
            raise ValueError(f"聚合产物不属于请求的 dataset_id：{destination}")
        output_sha256 = _file_sha256(output_path)
        frame = pl.read_parquet(output_path)
        validate_standard_frame(frame, contract)
        if (
            metadata.get("output_sha256") != output_sha256
            or metadata.get("row_count") != frame.height
            or set(frame.get_column("interval").to_list()) != {interval}
        ):
            raise ValueError(f"聚合产物内容或行数不一致：{destination}")
        frames.append(frame)
        references.append(
            DerivedPartitionReference(
                data_type=data_type.value,
                path=_relative_to_workspace(output_path, data_root),
                sha256=output_sha256,
                aggregation_path=_relative_to_workspace(aggregation_path, data_root),
                aggregation_sha256=_file_sha256(aggregation_path),
                row_count=frame.height,
            )
        )
    return pl.concat(frames).sort("open_time"), tuple(references)


def _load_manifest_frame(
    data_root: Path,
    manifest: DatasetManifest,
    data_type: StandardDataType,
) -> pl.DataFrame:
    paths = [
        _resolve_manifest_path(data_root, partition.path)
        for partition in manifest.partitions
        if partition.data_type == data_type.value
    ]
    if not paths:
        raise ValueError(f"Dataset Manifest 缺少 {data_type.value}")
    return pl.concat([pl.read_parquet(path) for path in paths])


def _select_with_warmup(
    frame: pl.DataFrame,
    selection: BacktestDataSelection,
) -> pl.DataFrame:
    matching = frame.filter(
        (pl.col("symbol") == selection.symbol) & (pl.col("interval") == selection.interval)
    ).sort("open_time")
    formal = matching.filter(
        (pl.col("open_time") >= selection.start) & (pl.col("open_time") <= selection.end)
    )
    if formal.is_empty():
        raise ValueError("所选正式时间区间内没有历史数据")
    if formal.get_column("open_time")[0] != selection.start:
        raise ValueError("正式回测起点没有对应的完整 Bar")
    warmup = matching.filter(pl.col("open_time") < selection.start).tail(selection.warmup_bars)
    if warmup.height != selection.warmup_bars:
        raise ValueError("Dataset 覆盖不足以满足 warmup_bars")
    selected = pl.concat([warmup, formal]) if warmup.height else formal
    times = selected.get_column("open_time").to_list()
    duration = INTERVAL_DURATIONS[selection.interval]
    if any(right - left != duration for left, right in zip(times, times[1:], strict=False)):
        raise ValueError("预热和正式回测区间包含 Bar 缺口")
    return selected


def _align_market_data(
    bars: tuple[Bar, ...],
    mark_frame: pl.DataFrame,
    funding_frame: pl.DataFrame,
    instrument_frame: pl.DataFrame,
) -> tuple[AlignedMarketData, ...]:
    mark_rows = {(row["symbol"], row["open_time"]): row for row in mark_frame.iter_rows(named=True)}
    funding_rows = sorted(funding_frame.iter_rows(named=True), key=lambda row: row["funding_time"])
    instrument_rows = sorted(
        instrument_frame.iter_rows(named=True), key=lambda row: row["observed_at"]
    )
    if not instrument_rows:
        raise ValueError("Dataset 缺少合约规则")
    instrument_row = instrument_rows[-1]
    instrument = InstrumentRulesSnapshot(
        observed_at=_as_utc(instrument_row["observed_at"], "observed_at"),
        status=instrument_row["status"],
        contract_type=instrument_row["contract_type"],
        price_tick=instrument_row["price_tick"],
        quantity_step=instrument_row["quantity_step"],
        min_quantity=instrument_row["min_quantity"],
        min_notional=instrument_row["min_notional"],
    )
    result: list[AlignedMarketData] = []
    previous_close = bars[0].open_time
    for index, bar in enumerate(bars):
        mark = mark_rows.get((bar.symbol, bar.open_time))
        if mark is None or mark["close_time"] != bar.close_time:
            raise ValueError(f"成交价与标记价格 Bar 无法对齐：{bar.open_time.isoformat()}")
        events = tuple(
            FundingRateEvent(
                funding_time=_as_utc(row["funding_time"], "funding_time"),
                funding_rate=row["funding_rate"],
                mark_price=row["mark_price"],
                rate_type=row["rate_type"],
            )
            for row in funding_rows
            if (
                (
                    row["funding_time"] >= previous_close
                    if index == 0
                    else row["funding_time"] > previous_close
                )
                and row["funding_time"] <= bar.close_time
            )
        )
        mark_bar = Bar(
            symbol=mark["symbol"],
            interval=mark["interval"],
            open_time=_as_utc(mark["open_time"], "open_time"),
            close_time=_as_utc(mark["close_time"], "close_time"),
            open=mark["open"],
            high=mark["high"],
            low=mark["low"],
            close=mark["close"],
            volume=Decimal("0"),
        )
        result.append(AlignedMarketData(bar, mark_bar, events, instrument))
        previous_close = bar.close_time
    return tuple(result)


def _require_requested_coverage(
    selection: BacktestDataSelection,
    manifest: DatasetManifest,
) -> None:
    coverage_start = datetime.fromisoformat(manifest.coverage["start"]).astimezone(UTC)
    coverage_end = datetime.fromisoformat(manifest.coverage["end"]).astimezone(UTC)
    if selection.start < coverage_start or selection.end > coverage_end:
        raise ValueError("请求时间区间超出 Dataset Manifest 覆盖范围")


def _resolve_manifest_path(data_root: Path, relative: str) -> Path:
    processed_root = (data_root / "processed").resolve()
    path = (data_root.resolve().parent / relative).resolve()
    if not path.is_relative_to(processed_root) or not path.is_file():
        raise ValueError(f"Manifest 引用路径无效或越界：{relative}")
    return path


def _resolve_declared_source(data_root: Path, declared: str) -> Path:
    candidate = Path(declared)
    path = (
        candidate.resolve() if candidate.is_absolute() else (data_root.parent / candidate).resolve()
    )
    if not path.is_relative_to((data_root / "processed").resolve()) or not path.is_file():
        raise ValueError(f"聚合来源路径无效或越界：{declared}")
    return path


def _relative_to_workspace(path: Path, data_root: Path) -> str:
    return path.resolve().relative_to(data_root.resolve().parent).as_posix()


def _read_json(path: Path, name: str) -> dict[str, object]:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
        raise ValueError(f"无法读取 {name}：{path}") from error
    if not isinstance(payload, dict):
        raise ValueError(f"{name} 必须是 JSON 对象：{path}")
    return payload


def _file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    try:
        with path.open("rb") as handle:
            for block in iter(lambda: handle.read(1024 * 1024), b""):
                digest.update(block)
    except OSError as error:
        raise ValueError(f"无法读取绑定产物：{path}") from error
    return digest.hexdigest()


def _require_bar_columns(frame: pl.DataFrame) -> None:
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


def _as_utc(value: object, field_name: str) -> datetime:
    """确认 Parquet 中的时间戳已规范为 UTC。"""
    if not isinstance(value, datetime):
        raise ValueError(f"{field_name} 必须是 datetime")
    if value.tzinfo is None:
        raise ValueError(f"{field_name} 必须带 UTC 时区")
    return value.astimezone(UTC)


def _bars_from_frame(frame: pl.DataFrame) -> Iterable[Bar]:
    _require_bar_columns(frame)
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
