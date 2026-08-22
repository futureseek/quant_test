"""Versioned standard-data contracts for Binance USD-M perpetual facts."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import timedelta
from decimal import Decimal
from enum import StrEnum
from typing import Final, TypeAlias

import polars as pl

from quant.core.instruments import MarketType

SCHEMA_VERSION: Final = 1
QUALITY_REPORT_VERSION: Final = 1
DATASET_MANIFEST_VERSION: Final = 1
UNIVERSE_MANIFEST_VERSION: Final = 1

EXCHANGE_BINANCE: Final = "binance"
DECIMAL_38_18: Final = pl.Decimal(precision=38, scale=18)
UTC_DATETIME: Final = pl.Datetime(time_unit="us", time_zone="UTC")
SUPPORTED_INTERVALS: Final = frozenset({"1m", "5m", "15m", "1h"})
INTERVAL_DURATIONS: Final = {
    "1m": timedelta(minutes=1),
    "5m": timedelta(minutes=5),
    "15m": timedelta(minutes=15),
    "1h": timedelta(hours=1),
}

SchemaType: TypeAlias = pl.DataType | type[pl.DataType]
_SYMBOL_PATTERN = re.compile(r"[A-Z0-9]+")


class StandardDataType(StrEnum):
    """The five standard market-fact families in the first USD-M baseline."""

    TRADE_KLINES = "trade_klines"
    MARK_PRICE_KLINES = "mark_price_klines"
    FUNDING_RATES = "funding_rates"
    INSTRUMENTS = "instruments"
    OPEN_INTEREST = "open_interest"


@dataclass(frozen=True, slots=True)
class ContractVersions:
    """Versions attached to schemas and future metadata envelopes."""

    schema_version: int = SCHEMA_VERSION
    quality_report_version: int = QUALITY_REPORT_VERSION
    dataset_manifest_version: int = DATASET_MANIFEST_VERSION
    universe_manifest_version: int = UNIVERSE_MANIFEST_VERSION


CONTRACT_VERSIONS: Final = ContractVersions()


@dataclass(frozen=True, slots=True)
class MetadataContract:
    """The required version field for a future metadata envelope."""

    name: str
    version_field: str
    version: int


METADATA_CONTRACTS: Final = {
    "quality_report": MetadataContract("quality_report", "schema_version", QUALITY_REPORT_VERSION),
    "dataset_manifest": MetadataContract(
        "dataset_manifest", "schema_version", DATASET_MANIFEST_VERSION
    ),
    "universe_manifest": MetadataContract(
        "universe_manifest", "schema_version", UNIVERSE_MANIFEST_VERSION
    ),
}


@dataclass(frozen=True, slots=True)
class StandardDataContract:
    """A strict Parquet schema plus its identity and value constraints."""

    data_type: StandardDataType
    schema_version: int
    schema: dict[str, SchemaType]
    unique_key: tuple[str, ...]
    positive_decimal_fields: tuple[str, ...] = ()
    non_negative_decimal_fields: tuple[str, ...] = ()
    non_negative_integer_fields: tuple[str, ...] = ()


_KLINE_IDENTITY_SCHEMA: dict[str, SchemaType] = {
    "exchange": pl.String,
    "market_type": pl.String,
    "symbol": pl.String,
    "interval": pl.String,
    "open_time": UTC_DATETIME,
    "close_time": UTC_DATETIME,
}

TRADE_KLINE_CONTRACT: Final = StandardDataContract(
    data_type=StandardDataType.TRADE_KLINES,
    schema_version=SCHEMA_VERSION,
    schema={
        **_KLINE_IDENTITY_SCHEMA,
        "open": DECIMAL_38_18,
        "high": DECIMAL_38_18,
        "low": DECIMAL_38_18,
        "close": DECIMAL_38_18,
        "volume": DECIMAL_38_18,
        "quote_volume": DECIMAL_38_18,
        "trade_count": pl.Int64,
        "taker_buy_base_volume": DECIMAL_38_18,
        "taker_buy_quote_volume": DECIMAL_38_18,
    },
    unique_key=("exchange", "market_type", "symbol", "interval", "open_time"),
    positive_decimal_fields=("open", "high", "low", "close"),
    non_negative_decimal_fields=(
        "volume",
        "quote_volume",
        "taker_buy_base_volume",
        "taker_buy_quote_volume",
    ),
    non_negative_integer_fields=("trade_count",),
)

MARK_PRICE_KLINE_CONTRACT: Final = StandardDataContract(
    data_type=StandardDataType.MARK_PRICE_KLINES,
    schema_version=SCHEMA_VERSION,
    schema={
        **_KLINE_IDENTITY_SCHEMA,
        "open": DECIMAL_38_18,
        "high": DECIMAL_38_18,
        "low": DECIMAL_38_18,
        "close": DECIMAL_38_18,
    },
    unique_key=("exchange", "market_type", "symbol", "interval", "open_time"),
    positive_decimal_fields=("open", "high", "low", "close"),
)

FUNDING_RATE_CONTRACT: Final = StandardDataContract(
    data_type=StandardDataType.FUNDING_RATES,
    schema_version=SCHEMA_VERSION,
    schema={
        "exchange": pl.String,
        "market_type": pl.String,
        "symbol": pl.String,
        "funding_time": UTC_DATETIME,
        "funding_rate": DECIMAL_38_18,
        "mark_price": DECIMAL_38_18,
        "rate_type": pl.String,
    },
    unique_key=("exchange", "market_type", "symbol", "funding_time"),
    positive_decimal_fields=("mark_price",),
)

INSTRUMENT_CONTRACT: Final = StandardDataContract(
    data_type=StandardDataType.INSTRUMENTS,
    schema_version=SCHEMA_VERSION,
    schema={
        "observed_at": UTC_DATETIME,
        "exchange": pl.String,
        "market_type": pl.String,
        "symbol": pl.String,
        "status": pl.String,
        "contract_type": pl.String,
        "onboard_date": UTC_DATETIME,
        "base_asset": pl.String,
        "quote_asset": pl.String,
        "margin_asset": pl.String,
        "price_tick": DECIMAL_38_18,
        "quantity_step": DECIMAL_38_18,
        "min_quantity": DECIMAL_38_18,
        "min_notional": DECIMAL_38_18,
        "supported_order_types": pl.List(pl.String),
        "raw_snapshot_sha256": pl.String,
    },
    unique_key=("observed_at", "exchange", "market_type", "symbol"),
    positive_decimal_fields=(
        "price_tick",
        "quantity_step",
        "min_quantity",
        "min_notional",
    ),
)

OPEN_INTEREST_CONTRACT: Final = StandardDataContract(
    data_type=StandardDataType.OPEN_INTEREST,
    schema_version=SCHEMA_VERSION,
    schema={
        "exchange": pl.String,
        "market_type": pl.String,
        "symbol": pl.String,
        "period": pl.String,
        "timestamp": UTC_DATETIME,
        "open_interest_quantity": DECIMAL_38_18,
        "open_interest_value": DECIMAL_38_18,
    },
    unique_key=("exchange", "market_type", "symbol", "period", "timestamp"),
    non_negative_decimal_fields=("open_interest_quantity", "open_interest_value"),
)

STANDARD_CONTRACTS: Final = {
    contract.data_type: contract
    for contract in (
        TRADE_KLINE_CONTRACT,
        MARK_PRICE_KLINE_CONTRACT,
        FUNDING_RATE_CONTRACT,
        INSTRUMENT_CONTRACT,
        OPEN_INTEREST_CONTRACT,
    )
}


def dataframe_from_rows(
    rows: list[dict[str, object]], contract: StandardDataContract
) -> pl.DataFrame:
    """Build and validate a standard frame without lossy type inference."""
    frame = pl.DataFrame(rows, schema=contract.schema, strict=True)
    validate_standard_frame(frame, contract)
    return frame


def validate_standard_frame(frame: pl.DataFrame, contract: StandardDataContract) -> None:
    """Reject facts that do not exactly satisfy a versioned USD-M contract."""
    actual_schema = dict(frame.schema)
    if actual_schema != contract.schema:
        raise ValueError(
            f"{contract.data_type} schema 不匹配：期望 {contract.schema}，实际 {actual_schema}"
        )
    if frame.null_count().sum_horizontal().item() != 0:
        raise ValueError(f"{contract.data_type} 不允许空值")

    duplicate_count = frame.height - frame.unique(subset=list(contract.unique_key)).height
    if duplicate_count:
        raise ValueError(f"{contract.data_type} 存在 {duplicate_count} 个重复唯一键")

    _require_column_values(frame, "exchange", {EXCHANGE_BINANCE})
    _require_column_values(frame, "market_type", {MarketType.PERPETUAL.value})
    _validate_symbols(frame)
    _validate_intervals(frame)
    _validate_decimal_ranges(frame, contract)
    _validate_kline_times(frame, contract)


def _require_column_values(frame: pl.DataFrame, column: str, allowed: set[str]) -> None:
    actual = set(frame.get_column(column).to_list())
    invalid = actual.difference(allowed)
    if invalid:
        raise ValueError(f"{column} 包含非法值：{sorted(invalid)}")


def _validate_symbols(frame: pl.DataFrame) -> None:
    invalid = [
        symbol
        for symbol in frame.get_column("symbol").to_list()
        if not isinstance(symbol, str) or _SYMBOL_PATTERN.fullmatch(symbol) is None
    ]
    if invalid:
        raise ValueError(f"symbol 必须是大写 Binance 标的：{invalid}")


def _validate_intervals(frame: pl.DataFrame) -> None:
    for column in ("interval", "period"):
        if column in frame.columns:
            _require_column_values(frame, column, set(SUPPORTED_INTERVALS))


def _validate_decimal_ranges(frame: pl.DataFrame, contract: StandardDataContract) -> None:
    zero = Decimal(0)
    for column in contract.positive_decimal_fields:
        if any(value <= zero for value in frame.get_column(column).to_list()):
            raise ValueError(f"{column} 必须大于 0")
    for column in contract.non_negative_decimal_fields:
        if any(value < zero for value in frame.get_column(column).to_list()):
            raise ValueError(f"{column} 不能小于 0")
    for column in contract.non_negative_integer_fields:
        if any(value < 0 for value in frame.get_column(column).to_list()):
            raise ValueError(f"{column} 不能小于 0")


def _validate_kline_times(frame: pl.DataFrame, contract: StandardDataContract) -> None:
    if "open_time" not in contract.schema:
        return
    invalid_count = 0
    for open_time, close_time, interval in frame.select(
        "open_time", "close_time", "interval"
    ).iter_rows():
        if close_time - open_time != INTERVAL_DURATIONS[interval]:
            invalid_count += 1
    if invalid_count:
        raise ValueError("K 线时间必须符合对应周期的左闭右开边界")
