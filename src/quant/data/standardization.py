"""Exact normalization of Binance USD-M raw facts into partitioned Parquet."""

from __future__ import annotations

import csv
import hashlib
import io
import json
import os
import tempfile
import zipfile
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Final

import polars as pl

from quant.data.binance import validate_month
from quant.data.contracts import (
    FUNDING_RATE_CONTRACT,
    INSTRUMENT_CONTRACT,
    INTERVAL_DURATIONS,
    MARK_PRICE_KLINE_CONTRACT,
    OPEN_INTEREST_CONTRACT,
    TRADE_KLINE_CONTRACT,
    StandardDataContract,
    StandardDataType,
    dataframe_from_rows,
    validate_standard_frame,
)
from quant.data.paths import UsdmDataPaths
from quant.data.usdm_sources import FUNDING_RATE_COLUMNS, KLINE_COLUMNS

_EPOCH: Final = datetime(1970, 1, 1, tzinfo=UTC)
_PARQUET_FILENAME: Final = "data.parquet"
_PROVENANCE_FILENAME: Final = "normalization.json"


@dataclass(frozen=True, slots=True)
class SourceReference:
    """Immutable identity and observation time for one raw input."""

    path: Path
    sha256: str
    downloaded_at: datetime


@dataclass(frozen=True, slots=True)
class PartitionSummary:
    """One written or idempotently reused standard partition."""

    data_type: StandardDataType
    path: Path
    row_count: int
    min_event_time: datetime
    max_event_time: datetime
    reused: bool


@dataclass(frozen=True, slots=True)
class StandardizationResult:
    """The four historical facts standardized by the controlled monthly job."""

    partitions: tuple[PartitionSummary, ...]

    @property
    def row_counts(self) -> dict[StandardDataType, int]:
        result: dict[StandardDataType, int] = {}
        for partition in self.partitions:
            result[partition.data_type] = result.get(partition.data_type, 0) + partition.row_count
        return result


def normalize_kline_archive(
    contents: bytes,
    *,
    symbol: str,
    interval: str,
    data_type: StandardDataType,
) -> pl.DataFrame:
    """Normalize one official trade or mark-price K-line archive without Float64."""
    if data_type not in {
        StandardDataType.TRADE_KLINES,
        StandardDataType.MARK_PRICE_KLINES,
    }:
        raise ValueError(f"K 线标准化不支持数据类型：{data_type}")
    if interval not in INTERVAL_DURATIONS:
        raise ValueError(f"不支持的标准周期：{interval}")
    normalized_symbol = _normalize_symbol(symbol)
    raw_rows = _read_archive_rows(contents, KLINE_COLUMNS)
    rows: list[dict[str, object]] = []
    for row_number, raw in enumerate(raw_rows, start=2):
        open_time, open_resolution = _parse_epoch(raw["open_time"], "open_time")
        raw_close_time, close_resolution = _parse_epoch(raw["close_time"], "close_time")
        close_time = open_time + INTERVAL_DURATIONS[interval]
        if open_resolution != close_resolution or raw_close_time != close_time - close_resolution:
            raise ValueError(f"K 线第 {row_number} 行原始闭合边界无效")
        base: dict[str, object] = {
            "exchange": "binance",
            "market_type": "perpetual",
            "symbol": normalized_symbol,
            "interval": interval,
            "open_time": open_time,
            "close_time": close_time,
            "open": _parse_decimal(raw["open"], "open"),
            "high": _parse_decimal(raw["high"], "high"),
            "low": _parse_decimal(raw["low"], "low"),
            "close": _parse_decimal(raw["close"], "close"),
        }
        if data_type is StandardDataType.TRADE_KLINES:
            try:
                trade_count = int(raw["count"])
            except ValueError as error:
                raise ValueError(f"count 不是整数：{raw['count']!r}") from error
            base.update(
                {
                    "volume": _parse_decimal(raw["volume"], "volume"),
                    "quote_volume": _parse_decimal(raw["quote_volume"], "quote_volume"),
                    "trade_count": trade_count,
                    "taker_buy_base_volume": _parse_decimal(
                        raw["taker_buy_volume"], "taker_buy_volume"
                    ),
                    "taker_buy_quote_volume": _parse_decimal(
                        raw["taker_buy_quote_volume"], "taker_buy_quote_volume"
                    ),
                }
            )
        rows.append(base)
    contract = (
        TRADE_KLINE_CONTRACT
        if data_type is StandardDataType.TRADE_KLINES
        else MARK_PRICE_KLINE_CONTRACT
    )
    return dataframe_from_rows(rows, contract)


def normalize_funding_rate_history(
    archive_contents: bytes,
    rest_payload: object,
    *,
    symbol: str,
) -> pl.DataFrame:
    """Cross-check archive rates and enrich them with exact REST funding mark prices."""
    normalized_symbol = _normalize_symbol(symbol)
    archive_rows = _read_archive_rows(archive_contents, FUNDING_RATE_COLUMNS)
    archive_rates: dict[datetime, Decimal] = {}
    for raw in archive_rows:
        funding_time, _ = _parse_epoch(raw["calc_time"], "calc_time")
        rate = _parse_decimal(raw["last_funding_rate"], "last_funding_rate")
        if funding_time in archive_rates:
            raise ValueError(f"资金费率归档包含重复事件：{funding_time.isoformat()}")
        archive_rates[funding_time] = rate

    if not isinstance(rest_payload, list) or not rest_payload:
        raise ValueError("fundingRate REST 响应必须是非空数组")
    rows: list[dict[str, object]] = []
    rest_rates: dict[datetime, Decimal] = {}
    for index, item in enumerate(rest_payload, start=1):
        if not isinstance(item, dict):
            raise ValueError(f"fundingRate REST 第 {index} 项必须是对象")
        if item.get("symbol") != normalized_symbol:
            raise ValueError(f"fundingRate REST 第 {index} 项标的不匹配")
        funding_time, _ = _parse_epoch(item.get("fundingTime"), "fundingTime")
        rate = _parse_decimal(item.get("fundingRate"), "fundingRate")
        if funding_time in rest_rates:
            raise ValueError(f"fundingRate REST 包含重复事件：{funding_time.isoformat()}")
        rest_rates[funding_time] = rate
        rate_type = item.get("rateType", "Regular")
        if not isinstance(rate_type, str) or not rate_type:
            raise ValueError("rateType 必须是非空字符串")
        rows.append(
            {
                "exchange": "binance",
                "market_type": "perpetual",
                "symbol": normalized_symbol,
                "funding_time": funding_time,
                "funding_rate": rate,
                "mark_price": _parse_decimal(item.get("markPrice"), "markPrice"),
                "rate_type": rate_type.lower(),
            }
        )
    if archive_rates != rest_rates:
        missing_rest = sorted(set(archive_rates).difference(rest_rates))
        missing_archive = sorted(set(rest_rates).difference(archive_rates))
        mismatched = sorted(
            timestamp
            for timestamp in set(archive_rates).intersection(rest_rates)
            if archive_rates[timestamp] != rest_rates[timestamp]
        )
        raise ValueError(
            "资金费率归档与 REST 不一致："
            f"REST 缺失 {len(missing_rest)}，归档缺失 {len(missing_archive)}，"
            f"费率冲突 {len(mismatched)}"
        )
    return dataframe_from_rows(rows, FUNDING_RATE_CONTRACT).sort("funding_time")


def normalize_instrument_snapshot(
    payload: object,
    *,
    symbol: str,
    observed_at: datetime,
    raw_snapshot_sha256: str,
) -> pl.DataFrame:
    """Normalize one symbol from an exact exchangeInfo snapshot."""
    normalized_symbol = _normalize_symbol(symbol)
    observed = _require_utc(observed_at, "observed_at")
    if not isinstance(payload, dict) or not isinstance(payload.get("symbols"), list):
        raise ValueError("exchangeInfo 缺少 symbols 数组")
    matches = [
        item
        for item in payload["symbols"]
        if isinstance(item, dict) and item.get("symbol") == normalized_symbol
    ]
    if len(matches) != 1:
        raise ValueError(f"exchangeInfo 中应恰好包含一个 {normalized_symbol}")
    item = matches[0]
    filters = item.get("filters")
    if not isinstance(filters, list):
        raise ValueError("exchangeInfo filters 必须是数组")
    by_type = {
        value["filterType"]: value
        for value in filters
        if isinstance(value, dict) and isinstance(value.get("filterType"), str)
    }
    price_filter = _required_filter(by_type, "PRICE_FILTER")
    lot_filter = _required_filter(by_type, "LOT_SIZE")
    notional_filter = by_type.get("MIN_NOTIONAL") or by_type.get("NOTIONAL")
    if notional_filter is None:
        raise ValueError("exchangeInfo 缺少 MIN_NOTIONAL/NOTIONAL filter")
    onboard_date, _ = _parse_epoch(item.get("onboardDate"), "onboardDate")
    order_types = item.get("orderTypes")
    if not isinstance(order_types, list) or not all(
        isinstance(value, str) for value in order_types
    ):
        raise ValueError("exchangeInfo orderTypes 必须是字符串数组")
    row: dict[str, object] = {
        "observed_at": observed,
        "exchange": "binance",
        "market_type": "perpetual",
        "symbol": normalized_symbol,
        "status": _required_string(item, "status"),
        "contract_type": _required_string(item, "contractType"),
        "onboard_date": onboard_date,
        "base_asset": _required_string(item, "baseAsset"),
        "quote_asset": _required_string(item, "quoteAsset"),
        "margin_asset": _required_string(item, "marginAsset"),
        "price_tick": _parse_decimal(price_filter.get("tickSize"), "tickSize"),
        "quantity_step": _parse_decimal(lot_filter.get("stepSize"), "stepSize"),
        "min_quantity": _parse_decimal(lot_filter.get("minQty"), "minQty"),
        "min_notional": _parse_decimal(
            notional_filter.get("notional", notional_filter.get("minNotional")),
            "minNotional",
        ),
        "supported_order_types": order_types,
        "raw_snapshot_sha256": _validate_sha256(raw_snapshot_sha256),
    }
    return dataframe_from_rows([row], INSTRUMENT_CONTRACT)


def normalize_open_interest_history(
    payload: object,
    *,
    symbol: str,
    period: str = "5m",
) -> pl.DataFrame:
    """Normalize official open-interest-history strings without inventing old data."""
    normalized_symbol = _normalize_symbol(symbol)
    if not isinstance(payload, list) or not payload:
        raise ValueError("Open Interest 响应必须是非空数组")
    rows: list[dict[str, object]] = []
    for index, item in enumerate(payload, start=1):
        if not isinstance(item, dict):
            raise ValueError(f"Open Interest 第 {index} 项必须是对象")
        if "symbol" in item and item["symbol"] != normalized_symbol:
            raise ValueError(f"Open Interest 第 {index} 项标的不匹配")
        timestamp, _ = _parse_epoch(item.get("timestamp"), "timestamp")
        rows.append(
            {
                "exchange": "binance",
                "market_type": "perpetual",
                "symbol": normalized_symbol,
                "period": period,
                "timestamp": timestamp,
                "open_interest_quantity": _parse_decimal(
                    item.get("sumOpenInterest"), "sumOpenInterest"
                ),
                "open_interest_value": _parse_decimal(
                    item.get("sumOpenInterestValue"), "sumOpenInterestValue"
                ),
            }
        )
    return dataframe_from_rows(rows, OPEN_INTEREST_CONTRACT).sort("timestamp")


def standardize_usdm_month(
    *,
    data_root: Path,
    symbol: str = "BTCUSDT",
    interval: str = "1m",
    month: str = "2026-07",
    instrument_observation_date: date | None = None,
) -> StandardizationResult:
    """Standardize the controlled DATA-002 raw set into safe daily partitions."""
    validate_month(month)
    normalized_symbol = _normalize_symbol(symbol)
    paths = UsdmDataPaths(data_root)
    year, month_number = month.split("-")
    trade = _load_source(
        paths.raw_directory(StandardDataType.TRADE_KLINES)
        / normalized_symbol
        / interval
        / year
        / month_number,
        f"{normalized_symbol}-{interval}-{month}.zip",
    )
    mark = _load_source(
        paths.raw_directory(StandardDataType.MARK_PRICE_KLINES)
        / normalized_symbol
        / interval
        / year
        / month_number,
        f"{normalized_symbol}-{interval}-{month}.zip",
    )
    funding = _load_source(
        paths.raw_directory(StandardDataType.FUNDING_RATES)
        / normalized_symbol
        / year
        / month_number,
        f"{normalized_symbol}-fundingRate-{month}.zip",
    )
    funding_history = _load_source(
        paths.raw_directory(StandardDataType.FUNDING_RATES)
        / normalized_symbol
        / year
        / month_number
        / "rest",
        "fundingRateHistory.json",
    )
    instrument = _load_instrument_source(paths, instrument_observation_date)

    trade_frame = normalize_kline_archive(
        trade.path.read_bytes(),
        symbol=normalized_symbol,
        interval=interval,
        data_type=StandardDataType.TRADE_KLINES,
    )
    mark_frame = normalize_kline_archive(
        mark.path.read_bytes(),
        symbol=normalized_symbol,
        interval=interval,
        data_type=StandardDataType.MARK_PRICE_KLINES,
    )
    funding_frame = normalize_funding_rate_history(
        funding.path.read_bytes(),
        json.loads(funding_history.path.read_bytes()),
        symbol=normalized_symbol,
    )
    instrument_frame = normalize_instrument_snapshot(
        json.loads(instrument.path.read_bytes()),
        symbol=normalized_symbol,
        observed_at=instrument.downloaded_at,
        raw_snapshot_sha256=instrument.sha256,
    )

    summaries: list[PartitionSummary] = []
    cases = (
        (trade_frame, TRADE_KLINE_CONTRACT, (trade,)),
        (mark_frame, MARK_PRICE_KLINE_CONTRACT, (mark,)),
        (funding_frame, FUNDING_RATE_CONTRACT, (funding, funding_history)),
        (instrument_frame, INSTRUMENT_CONTRACT, (instrument,)),
    )
    for frame, contract, sources in cases:
        summaries.extend(_write_daily_partitions(frame, contract, paths, sources))
    return StandardizationResult(tuple(summaries))


def _write_daily_partitions(
    frame: pl.DataFrame,
    contract: StandardDataContract,
    paths: UsdmDataPaths,
    sources: Sequence[SourceReference],
) -> tuple[PartitionSummary, ...]:
    validate_standard_frame(frame, contract)
    event_column = _event_column(contract.data_type)
    processed_root = paths.processed_root.resolve()
    summaries: list[PartitionSummary] = []
    dates = sorted(set(frame.get_column(event_column).dt.date().to_list()))
    for partition_date in dates:
        partition = frame.filter(pl.col(event_column).dt.date() == partition_date).sort(
            list(contract.unique_key)
        )
        symbol = partition.item(0, "symbol")
        destination = (
            paths.processed_directory(contract.data_type)
            / symbol
            / f"{partition_date:%Y}"
            / f"{partition_date:%m}"
            / f"{partition_date:%d}"
        )
        if not destination.resolve().is_relative_to(processed_root):
            raise ValueError(f"标准分区越出 processed 根目录：{destination}")
        event_times = partition.get_column(event_column).to_list()
        metadata = _partition_metadata(
            contract,
            event_column,
            event_times,
            partition.height,
            sources,
            paths.data_root,
        )
        reused = _publish_partition(destination, partition, contract, metadata)
        summaries.append(
            PartitionSummary(
                contract.data_type,
                destination / _PARQUET_FILENAME,
                partition.height,
                min(event_times),
                max(event_times),
                reused,
            )
        )
    return tuple(summaries)


def _publish_partition(
    destination: Path,
    frame: pl.DataFrame,
    contract: StandardDataContract,
    metadata: Mapping[str, object],
) -> bool:
    parquet_path = destination / _PARQUET_FILENAME
    metadata_path = destination / _PROVENANCE_FILENAME
    if destination.exists():
        if not parquet_path.is_file() or not metadata_path.is_file():
            raise ValueError(f"标准分区已存在但不完整，拒绝覆盖：{destination}")
        existing = pl.read_parquet(parquet_path)
        validate_standard_frame(existing, contract)
        existing_metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
        if not existing.equals(frame) or existing_metadata != metadata:
            raise ValueError(f"标准分区内容冲突，拒绝覆盖：{destination}")
        return True

    destination.parent.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix=f".{destination.name}.staging-", dir=destination.parent))
    try:
        frame.write_parquet(staging / _PARQUET_FILENAME)
        (staging / _PROVENANCE_FILENAME).write_text(
            json.dumps(metadata, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        os.rename(staging, destination)
    except BaseException:
        if staging.exists():
            for child in staging.iterdir():
                child.unlink()
            staging.rmdir()
        raise
    return False


def _partition_metadata(
    contract: StandardDataContract,
    event_column: str,
    event_times: Sequence[datetime],
    row_count: int,
    sources: Sequence[SourceReference],
    data_root: Path,
) -> dict[str, object]:
    reference_root = data_root.resolve().parent
    return {
        "schema_version": 1,
        "standard_schema_version": contract.schema_version,
        "data_type": contract.data_type.value,
        "event_time_column": event_column,
        "row_count": row_count,
        "min_event_time": min(event_times).isoformat(),
        "max_event_time": max(event_times).isoformat(),
        "sources": [
            {
                "path": source.path.resolve().relative_to(reference_root).as_posix(),
                "sha256": source.sha256,
                "downloaded_at": source.downloaded_at.isoformat(),
            }
            for source in sources
        ],
    }


def _load_source(directory: Path, filename: str) -> SourceReference:
    path = directory / filename
    metadata_path = directory / "metadata.json"
    if not path.is_file() or not metadata_path.is_file():
        raise ValueError(f"原始输入不完整：{directory}")
    try:
        metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise ValueError(f"原始 metadata 无效：{metadata_path}") from error
    if not isinstance(metadata, dict):
        raise ValueError(f"原始 metadata 必须是对象：{metadata_path}")
    sha256 = _validate_sha256(metadata.get("sha256"))
    actual_sha256 = hashlib.sha256(path.read_bytes()).hexdigest()
    if actual_sha256 != sha256:
        raise ValueError(f"原始输入 SHA-256 不匹配：{path}")
    downloaded_at = _parse_iso_utc(metadata.get("downloaded_at"), "downloaded_at")
    return SourceReference(path, sha256, downloaded_at)


def _load_instrument_source(paths: UsdmDataPaths, observation_date: date | None) -> SourceReference:
    root = paths.raw_directory(StandardDataType.INSTRUMENTS)
    if observation_date is not None:
        return _load_source(root / f"{observation_date:%Y/%m/%d}", "exchangeInfo.json")
    candidates = sorted(root.glob("[0-9][0-9][0-9][0-9]/[0-9][0-9]/[0-9][0-9]/exchangeInfo.json"))
    if not candidates:
        raise ValueError("没有可用的 exchangeInfo 原始快照")
    selected = candidates[-1]
    return _load_source(selected.parent, selected.name)


def _read_archive_rows(contents: bytes, expected_columns: tuple[str, ...]) -> list[dict[str, str]]:
    try:
        with zipfile.ZipFile(io.BytesIO(contents)) as archive:
            names = [name for name in archive.namelist() if name.lower().endswith(".csv")]
            if len(names) != 1:
                raise ValueError("归档中应恰好包含一个 CSV 文件")
            csv_contents = archive.read(names[0]).decode("utf-8-sig")
    except zipfile.BadZipFile as error:
        raise ValueError("原始输入不是有效 ZIP") from error
    except UnicodeDecodeError as error:
        raise ValueError("归档 CSV 不是 UTF-8") from error
    reader = csv.DictReader(io.StringIO(csv_contents))
    if tuple(reader.fieldnames or ()) != expected_columns:
        raise ValueError("归档 CSV 字段与标准化适配器不匹配")
    rows = list(reader)
    if not rows:
        raise ValueError("归档 CSV 没有数据行")
    if any(None in row or any(value is None for value in row.values()) for row in rows):
        raise ValueError("归档 CSV 存在字段数量错误")
    return rows


def _parse_decimal(value: object, field: str) -> Decimal:
    if not isinstance(value, str) or not value:
        raise ValueError(f"{field} 必须是非空原始字符串")
    try:
        parsed = Decimal(value)
    except InvalidOperation as error:
        raise ValueError(f"{field} 不是有效 Decimal：{value!r}") from error
    if not parsed.is_finite():
        raise ValueError(f"{field} 不允许 NaN 或 Infinity")
    _, digits, exponent = parsed.as_tuple()
    assert isinstance(exponent, int)
    fraction_digits = max(-exponent, 0)
    integer_digits = max(len(digits) + exponent, 0)
    if fraction_digits > 18 or integer_digits > 20:
        raise ValueError(f"{field} 超出 Decimal(38,18)：{value!r}")
    return parsed


def _parse_epoch(value: object, field: str) -> tuple[datetime, timedelta]:
    if isinstance(value, int):
        raw = value
    elif isinstance(value, str):
        try:
            raw = int(value)
        except ValueError as error:
            raise ValueError(f"{field} 不是整数时间戳：{value!r}") from error
    else:
        raise ValueError(f"{field} 不是整数时间戳：{value!r}")
    absolute = abs(raw)
    if 10**12 <= absolute < 10**14:
        resolution = timedelta(milliseconds=1)
        microseconds = raw * 1000
    elif 10**15 <= absolute < 10**17:
        resolution = timedelta(microseconds=1)
        microseconds = raw
    else:
        raise ValueError(f"{field} 必须是毫秒或微秒 Unix 时间戳")
    return _EPOCH + timedelta(microseconds=microseconds), resolution


def _parse_iso_utc(value: object, field: str) -> datetime:
    if not isinstance(value, str):
        raise ValueError(f"{field} 必须是 ISO 时间字符串")
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError as error:
        raise ValueError(f"{field} 不是有效 ISO 时间") from error
    return _require_utc(parsed, field)


def _require_utc(value: datetime, field: str) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{field} 必须包含时区")
    return value.astimezone(UTC)


def _normalize_symbol(symbol: str) -> str:
    normalized = symbol.upper()
    if not normalized.isalnum() or not normalized.isascii():
        raise ValueError("symbol 必须是 Binance 大写字母数字标的")
    return normalized


def _required_filter(
    filters: Mapping[str, Mapping[str, object]], name: str
) -> Mapping[str, object]:
    value = filters.get(name)
    if value is None:
        raise ValueError(f"exchangeInfo 缺少 {name} filter")
    return value


def _required_string(item: Mapping[str, object], field: str) -> str:
    value = item.get(field)
    if not isinstance(value, str) or not value:
        raise ValueError(f"exchangeInfo {field} 必须是非空字符串")
    return value


def _validate_sha256(value: object) -> str:
    if not isinstance(value, str) or len(value) != 64:
        raise ValueError("raw_snapshot_sha256 必须是 64 位十六进制字符串")
    try:
        int(value, 16)
    except ValueError as error:
        raise ValueError("raw_snapshot_sha256 必须是 64 位十六进制字符串") from error
    return value.lower()


def _event_column(data_type: StandardDataType) -> str:
    return {
        StandardDataType.TRADE_KLINES: "open_time",
        StandardDataType.MARK_PRICE_KLINES: "open_time",
        StandardDataType.FUNDING_RATES: "funding_time",
        StandardDataType.INSTRUMENTS: "observed_at",
        StandardDataType.OPEN_INTEREST: "timestamp",
    }[data_type]
