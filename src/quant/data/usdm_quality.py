"""Blocking quality validation for standardized Binance USD-M monthly facts."""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
from calendar import monthrange
from dataclasses import asdict, dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Final

import polars as pl

from quant.data.binance import validate_month
from quant.data.contracts import (
    FUNDING_RATE_CONTRACT,
    INSTRUMENT_CONTRACT,
    MARK_PRICE_KLINE_CONTRACT,
    QUALITY_REPORT_VERSION,
    TRADE_KLINE_CONTRACT,
    StandardDataContract,
    StandardDataType,
)
from quant.data.paths import UsdmDataPaths

BLOCKING: Final = "blocking"
WARNING: Final = "warning"
PASSED: Final = "PASSED"
FAILED: Final = "FAILED"
_MAX_ISSUE_TIMESTAMPS: Final = 20


@dataclass(frozen=True, slots=True)
class QualityIssue:
    """One actionable issue with stable rule, location and sample timestamps."""

    rule_id: str
    severity: str
    message: str
    data_type: str | None = None
    partition: str | None = None
    timestamps: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class QualityRuleResult:
    """Deterministic outcome for one simplified DATA-004 rule group."""

    rule_id: str
    severity: str
    passed: bool
    issues: tuple[QualityIssue, ...]


@dataclass(frozen=True, slots=True)
class UsdmQualityReport:
    """Versioned monthly quality decision consumed by future publication."""

    schema_version: int
    exchange: str
    market_type: str
    symbol: str
    interval: str
    month: str
    status: str
    partition_count: int
    row_counts: dict[str, int]
    coverage: dict[str, dict[str, str | None]]
    blocking_issue_count: int
    warning_count: int
    rules: tuple[QualityRuleResult, ...]


@dataclass(frozen=True, slots=True)
class QualityReportResult:
    """A validated in-memory report and its immutable persisted location."""

    report: UsdmQualityReport
    path: Path
    sha256: str
    reused: bool


@dataclass(frozen=True, slots=True)
class _LoadedPartition:
    data_type: StandardDataType
    path: Path
    frame: pl.DataFrame
    metadata: dict[str, object]


def validate_usdm_month(
    *,
    data_root: Path,
    symbol: str = "BTCUSDT",
    interval: str = "1m",
    month: str = "2026-07",
) -> QualityReportResult:
    """Validate one standardized month and persist an immutable quality report."""
    validate_month(month)
    normalized_symbol = symbol.upper()
    if not normalized_symbol.isascii() or not normalized_symbol.isalnum():
        raise ValueError("symbol 必须是 Binance 大写字母数字标的")
    if interval != "1m":
        raise ValueError("精简 DATA-004 仅校验 1m 主事实")
    paths = UsdmDataPaths(data_root)
    year, month_number = month.split("-")

    trade, trade_load_issues = _load_month_partitions(
        paths,
        TRADE_KLINE_CONTRACT,
        normalized_symbol,
        year,
        month_number,
    )
    mark, mark_load_issues = _load_month_partitions(
        paths,
        MARK_PRICE_KLINE_CONTRACT,
        normalized_symbol,
        year,
        month_number,
    )
    funding, funding_load_issues = _load_month_partitions(
        paths,
        FUNDING_RATE_CONTRACT,
        normalized_symbol,
        year,
        month_number,
    )
    instruments, instrument_load_issues = _load_all_partitions(
        paths, INSTRUMENT_CONTRACT, normalized_symbol
    )
    all_partitions = trade + mark + funding + instruments

    schema_issues = (
        trade_load_issues + mark_load_issues + funding_load_issues + instrument_load_issues
    )
    schema_issues += _check_schema_and_nulls(all_partitions)
    identity_issues = _check_identity_and_order(all_partitions)
    continuity_issues = _check_kline_continuity(trade, mark, month)
    value_issues = _check_values(trade, mark, funding)
    coverage_issues = _check_trade_mark_coverage(trade, mark)
    funding_expected_count, funding_source_issues = _funding_source_expected_count(
        paths, normalized_symbol, year, month_number
    )
    funding_issues = funding_source_issues + _check_funding_provenance(
        funding, funding_expected_count
    )
    instrument_issues, instrument_warnings = _check_instruments(instruments, month)

    rules = (
        _rule("schema_and_nulls", BLOCKING, schema_issues),
        _rule("unique_keys_and_order", BLOCKING, identity_issues),
        _rule("kline_continuity", BLOCKING, continuity_issues),
        _rule("ohlc_and_quantities", BLOCKING, value_issues),
        _rule("trade_mark_coverage", BLOCKING, coverage_issues),
        _rule("funding_coverage", BLOCKING, funding_issues),
        _rule("instrument_rules", BLOCKING, instrument_issues),
        _rule("instrument_historical_approximation", WARNING, instrument_warnings),
    )
    blocking_count = sum(len(rule.issues) for rule in rules if rule.severity == BLOCKING)
    warning_count = sum(len(rule.issues) for rule in rules if rule.severity == WARNING)
    report = UsdmQualityReport(
        schema_version=QUALITY_REPORT_VERSION,
        exchange="binance",
        market_type="perpetual",
        symbol=normalized_symbol,
        interval=interval,
        month=month,
        status=PASSED if blocking_count == 0 else FAILED,
        partition_count=len(all_partitions),
        row_counts={
            StandardDataType.TRADE_KLINES.value: _row_count(trade),
            StandardDataType.MARK_PRICE_KLINES.value: _row_count(mark),
            StandardDataType.FUNDING_RATES.value: _row_count(funding),
            StandardDataType.INSTRUMENTS.value: _row_count(instruments),
        },
        coverage={
            StandardDataType.TRADE_KLINES.value: _coverage(trade, "open_time"),
            StandardDataType.MARK_PRICE_KLINES.value: _coverage(mark, "open_time"),
            StandardDataType.FUNDING_RATES.value: _coverage(funding, "funding_time"),
            StandardDataType.INSTRUMENTS.value: _coverage(instruments, "observed_at"),
        },
        blocking_issue_count=blocking_count,
        warning_count=warning_count,
        rules=rules,
    )
    return _publish_report(paths, report)


def _load_month_partitions(
    paths: UsdmDataPaths,
    contract: StandardDataContract,
    symbol: str,
    year: str,
    month: str,
) -> tuple[list[_LoadedPartition], list[QualityIssue]]:
    root = paths.processed_directory(contract.data_type) / symbol / year / month
    return _load_partition_paths(paths, contract, sorted(root.glob("*/data.parquet")))


def _load_all_partitions(
    paths: UsdmDataPaths,
    contract: StandardDataContract,
    symbol: str,
) -> tuple[list[_LoadedPartition], list[QualityIssue]]:
    root = paths.processed_directory(contract.data_type) / symbol
    return _load_partition_paths(paths, contract, sorted(root.glob("*/*/*/data.parquet")))


def _load_partition_paths(
    paths: UsdmDataPaths,
    contract: StandardDataContract,
    parquet_paths: list[Path],
) -> tuple[list[_LoadedPartition], list[QualityIssue]]:
    if not parquet_paths:
        return [], [
            QualityIssue(
                "schema_and_nulls",
                BLOCKING,
                f"缺少 {contract.data_type.value} 标准分区",
                contract.data_type.value,
            )
        ]
    loaded: list[_LoadedPartition] = []
    issues: list[QualityIssue] = []
    for parquet_path in parquet_paths:
        relative = _relative_path(parquet_path, paths.data_root)
        metadata_path = parquet_path.parent / "normalization.json"
        try:
            frame = pl.read_parquet(parquet_path)
        except Exception as error:  # Polars exposes several backend exception types.
            issues.append(
                QualityIssue(
                    "schema_and_nulls",
                    BLOCKING,
                    f"Parquet 无法读取：{type(error).__name__}",
                    contract.data_type.value,
                    relative,
                )
            )
            continue
        try:
            raw_metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
            issues.append(
                QualityIssue(
                    "schema_and_nulls",
                    BLOCKING,
                    f"normalization.json 无法读取：{type(error).__name__}",
                    contract.data_type.value,
                    relative,
                )
            )
            raw_metadata = {}
        if not isinstance(raw_metadata, dict):
            raw_metadata = {}
        loaded.append(_LoadedPartition(contract.data_type, parquet_path, frame, raw_metadata))
    return loaded, issues


def _check_schema_and_nulls(partitions: list[_LoadedPartition]) -> list[QualityIssue]:
    issues: list[QualityIssue] = []
    for partition in partitions:
        contract = _contract(partition.data_type)
        relative = _partition_path(partition)
        if dict(partition.frame.schema) != contract.schema:
            issues.append(
                QualityIssue(
                    "schema_and_nulls",
                    BLOCKING,
                    "Parquet Schema 与 DATA-001 不一致",
                    partition.data_type.value,
                    relative,
                )
            )
            continue
        null_count = int(partition.frame.null_count().sum_horizontal().sum())
        if null_count:
            issues.append(
                QualityIssue(
                    "schema_and_nulls",
                    BLOCKING,
                    f"包含 {null_count} 个空值",
                    partition.data_type.value,
                    relative,
                )
            )
    return issues


def _check_identity_and_order(partitions: list[_LoadedPartition]) -> list[QualityIssue]:
    issues: list[QualityIssue] = []
    for partition in partitions:
        contract = _contract(partition.data_type)
        if not set(contract.schema).issubset(partition.frame.columns):
            continue
        relative = _partition_path(partition)
        duplicate_count = (
            partition.frame.height - partition.frame.unique(subset=list(contract.unique_key)).height
        )
        event_column = _event_column(partition.data_type)
        times = partition.frame.get_column(event_column).to_list()
        if duplicate_count:
            duplicate_times = (
                partition.frame.group_by(list(contract.unique_key))
                .len()
                .filter(pl.col("len") > 1)
                .get_column(event_column)
                .to_list()
            )
            issues.append(
                QualityIssue(
                    "unique_keys_and_order",
                    BLOCKING,
                    f"包含 {duplicate_count} 个重复唯一键",
                    partition.data_type.value,
                    relative,
                    _timestamps(duplicate_times),
                )
            )
        if times != sorted(times):
            issues.append(
                QualityIssue(
                    "unique_keys_and_order",
                    BLOCKING,
                    "事件时间未按升序保存",
                    partition.data_type.value,
                    relative,
                )
            )
        expected_date = partition.path.parent.name
        wrong_dates = [value for value in times if f"{value:%d}" != expected_date]
        if wrong_dates:
            issues.append(
                QualityIssue(
                    "unique_keys_and_order",
                    BLOCKING,
                    "事件 UTC 日期与分区路径不一致",
                    partition.data_type.value,
                    relative,
                    _timestamps(wrong_dates),
                )
            )
    return issues


def _check_kline_continuity(
    trade: list[_LoadedPartition], mark: list[_LoadedPartition], month: str
) -> list[QualityIssue]:
    issues: list[QualityIssue] = []
    start, end = _month_bounds(month)
    expected_count = int((end - start) / timedelta(minutes=1))
    for data_type, partitions in (
        (StandardDataType.TRADE_KLINES, trade),
        (StandardDataType.MARK_PRICE_KLINES, mark),
    ):
        if not _all_have_schema(partitions):
            continue
        frame = _concat(partitions)
        times = frame.get_column("open_time").to_list()
        unique_times = set(times)
        missing: list[datetime] = []
        current = start
        while current < end:
            if current not in unique_times:
                missing.append(current)
            current += timedelta(minutes=1)
        outside = [value for value in times if value < start or value >= end]
        if len(unique_times) != expected_count or missing or outside:
            issues.append(
                QualityIssue(
                    "kline_continuity",
                    BLOCKING,
                    f"1m 覆盖不完整：缺失 {len(missing)}，越界 {len(outside)}",
                    data_type.value,
                    timestamps=_timestamps(missing + outside),
                )
            )
        invalid_boundaries = (
            frame.filter(pl.col("close_time") - pl.col("open_time") != pl.duration(minutes=1))
            .get_column("open_time")
            .to_list()
        )
        if invalid_boundaries:
            issues.append(
                QualityIssue(
                    "kline_continuity",
                    BLOCKING,
                    f"包含 {len(invalid_boundaries)} 根非完整 1m K 线",
                    data_type.value,
                    timestamps=_timestamps(invalid_boundaries),
                )
            )
    return issues


def _check_values(
    trade: list[_LoadedPartition],
    mark: list[_LoadedPartition],
    funding: list[_LoadedPartition],
) -> list[QualityIssue]:
    issues: list[QualityIssue] = []
    for data_type, partitions in (
        (StandardDataType.TRADE_KLINES, trade),
        (StandardDataType.MARK_PRICE_KLINES, mark),
    ):
        if not _all_have_schema(partitions):
            continue
        frame = _concat(partitions)
        invalid = (
            frame.filter(
                (pl.col("open") <= 0)
                | (pl.col("high") <= 0)
                | (pl.col("low") <= 0)
                | (pl.col("close") <= 0)
                | (pl.col("high") < pl.max_horizontal("open", "close", "low"))
                | (pl.col("low") > pl.min_horizontal("open", "close", "high"))
            )
            .get_column("open_time")
            .to_list()
        )
        if invalid:
            issues.append(
                QualityIssue(
                    "ohlc_and_quantities",
                    BLOCKING,
                    f"包含 {len(invalid)} 行非法 OHLC",
                    data_type.value,
                    timestamps=_timestamps(invalid),
                )
            )
        if data_type is StandardDataType.TRADE_KLINES:
            negative = (
                frame.filter(
                    (pl.col("volume") < 0)
                    | (pl.col("quote_volume") < 0)
                    | (pl.col("trade_count") < 0)
                    | (pl.col("taker_buy_base_volume") < 0)
                    | (pl.col("taker_buy_quote_volume") < 0)
                )
                .get_column("open_time")
                .to_list()
            )
            if negative:
                issues.append(
                    QualityIssue(
                        "ohlc_and_quantities",
                        BLOCKING,
                        f"包含 {len(negative)} 行负数量",
                        data_type.value,
                        timestamps=_timestamps(negative),
                    )
                )
    if _all_have_schema(funding):
        frame = _concat(funding)
        invalid_mark = frame.filter(pl.col("mark_price") <= 0).get_column("funding_time").to_list()
        if invalid_mark:
            issues.append(
                QualityIssue(
                    "ohlc_and_quantities",
                    BLOCKING,
                    f"包含 {len(invalid_mark)} 行非正资金费率标记价格",
                    StandardDataType.FUNDING_RATES.value,
                    timestamps=_timestamps(invalid_mark),
                )
            )
    return issues


def _check_trade_mark_coverage(
    trade: list[_LoadedPartition], mark: list[_LoadedPartition]
) -> list[QualityIssue]:
    if not _all_have_schema(trade) or not _all_have_schema(mark):
        return []
    trade_times = set(_concat(trade).get_column("open_time").to_list())
    mark_times = set(_concat(mark).get_column("open_time").to_list())
    trade_only = sorted(trade_times.difference(mark_times))
    mark_only = sorted(mark_times.difference(trade_times))
    if not trade_only and not mark_only:
        return []
    return [
        QualityIssue(
            "trade_mark_coverage",
            BLOCKING,
            f"成交价/标记价格覆盖不一致：仅成交价 {len(trade_only)}，仅标记价 {len(mark_only)}",
            timestamps=_timestamps(trade_only + mark_only),
        )
    ]


def _check_funding_provenance(
    partitions: list[_LoadedPartition], expected_count: int | None
) -> list[QualityIssue]:
    issues: list[QualityIssue] = []
    if not _all_have_schema(partitions):
        return issues
    frame = _concat(partitions)
    times = frame.get_column("funding_time").to_list()
    if expected_count is not None and frame.height != expected_count:
        issues.append(
            QualityIssue(
                "funding_coverage",
                BLOCKING,
                f"资金费率标准行数 {frame.height} 与 raw 声明 {expected_count} 不一致",
                StandardDataType.FUNDING_RATES.value,
                timestamps=_timestamps(times),
            )
        )
    duplicates = len(times) - len(set(times))
    if duplicates or times != sorted(times):
        issues.append(
            QualityIssue(
                "funding_coverage",
                BLOCKING,
                f"资金费率事件重复 {duplicates} 或未按时间升序",
                StandardDataType.FUNDING_RATES.value,
            )
        )
    for partition in partitions:
        relative = _partition_path(partition)
        metadata = partition.metadata
        event_times = partition.frame.get_column("funding_time").to_list()
        declared_count = metadata.get("row_count")
        declared_min = metadata.get("min_event_time")
        declared_max = metadata.get("max_event_time")
        actual_min = min(event_times).isoformat() if event_times else None
        actual_max = max(event_times).isoformat() if event_times else None
        if (
            declared_count != partition.frame.height
            or declared_min != actual_min
            or declared_max != actual_max
        ):
            issues.append(
                QualityIssue(
                    "funding_coverage",
                    BLOCKING,
                    "资金费率行数或时间范围与 normalization.json 不一致",
                    partition.data_type.value,
                    relative,
                    _timestamps(event_times),
                )
            )
    return issues


def _funding_source_expected_count(
    paths: UsdmDataPaths, symbol: str, year: str, month: str
) -> tuple[int | None, list[QualityIssue]]:
    metadata_path = (
        paths.raw_directory(StandardDataType.FUNDING_RATES)
        / symbol
        / year
        / month
        / "metadata.json"
    )
    relative = _relative_path(metadata_path, paths.data_root)
    try:
        metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
        expected_count = metadata["inspection"]["row_count"]
    except (OSError, UnicodeDecodeError, json.JSONDecodeError, KeyError, TypeError):
        return None, [
            QualityIssue(
                "funding_coverage",
                BLOCKING,
                "无法从 raw metadata 读取资金费率月度行数",
                StandardDataType.FUNDING_RATES.value,
                relative,
            )
        ]
    if not isinstance(expected_count, int) or expected_count < 1:
        return None, [
            QualityIssue(
                "funding_coverage",
                BLOCKING,
                "raw metadata 资金费率行数无效",
                StandardDataType.FUNDING_RATES.value,
                relative,
            )
        ]
    return expected_count, []


def _check_instruments(
    partitions: list[_LoadedPartition], month: str
) -> tuple[list[QualityIssue], list[QualityIssue]]:
    issues: list[QualityIssue] = []
    warnings: list[QualityIssue] = []
    if not _all_have_schema(partitions):
        return issues, warnings
    frame = _concat(partitions).sort("observed_at")
    latest = frame.tail(1)
    invalid = latest.filter(
        (pl.col("status") != "TRADING")
        | (pl.col("contract_type") != "PERPETUAL")
        | (pl.col("quote_asset") != "USDT")
        | (pl.col("margin_asset") != "USDT")
        | (pl.col("price_tick") <= Decimal(0))
        | (pl.col("quantity_step") <= Decimal(0))
        | (pl.col("min_quantity") <= Decimal(0))
        | (pl.col("min_notional") <= Decimal(0))
    )
    if invalid.height:
        issues.append(
            QualityIssue(
                "instrument_rules",
                BLOCKING,
                "最新合约规则不是可交易的 USDT 永续规则",
                StandardDataType.INSTRUMENTS.value,
                timestamps=_timestamps(invalid.get_column("observed_at").to_list()),
            )
        )
    _, month_end = _month_bounds(month)
    observed_at = latest.item(0, "observed_at")
    if observed_at >= month_end:
        warnings.append(
            QualityIssue(
                "instrument_historical_approximation",
                WARNING,
                "合约规则快照晚于研究月份，只能作为历史规则近似",
                StandardDataType.INSTRUMENTS.value,
                timestamps=(observed_at.isoformat(),),
            )
        )
    return issues, warnings


def _publish_report(paths: UsdmDataPaths, report: UsdmQualityReport) -> QualityReportResult:
    contents = (
        json.dumps(asdict(report), ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    ).encode()
    sha256 = hashlib.sha256(contents).hexdigest()
    year, month = report.month.split("-")
    directory = (
        paths.metadata_directory("quality") / "binance" / "usdm" / report.symbol / year / month
    )
    destination = directory / f"quality-report-{sha256[:16]}.json"
    if destination.exists():
        if destination.read_bytes() != contents:
            raise ValueError(f"质量报告哈希路径内容冲突：{destination}")
        return QualityReportResult(report, destination, sha256, True)
    directory.mkdir(parents=True, exist_ok=True)
    handle, temporary_name = tempfile.mkstemp(prefix=".quality-", suffix=".json", dir=directory)
    temporary = Path(temporary_name)
    try:
        with os.fdopen(handle, "wb") as output:
            output.write(contents)
        os.rename(temporary, destination)
    except BaseException:
        if temporary.exists():
            temporary.unlink()
        raise
    return QualityReportResult(report, destination, sha256, False)


def _rule(rule_id: str, severity: str, issues: list[QualityIssue]) -> QualityRuleResult:
    return QualityRuleResult(rule_id, severity, not issues, tuple(issues))


def _all_have_schema(partitions: list[_LoadedPartition]) -> bool:
    return bool(partitions) and all(
        dict(partition.frame.schema) == _contract(partition.data_type).schema
        for partition in partitions
    )


def _concat(partitions: list[_LoadedPartition]) -> pl.DataFrame:
    return pl.concat([partition.frame for partition in partitions])


def _row_count(partitions: list[_LoadedPartition]) -> int:
    return sum(partition.frame.height for partition in partitions)


def _coverage(partitions: list[_LoadedPartition], event_column: str) -> dict[str, str | None]:
    if not partitions or any(event_column not in partition.frame for partition in partitions):
        return {"min": None, "max": None}
    times = [
        value
        for partition in partitions
        for value in partition.frame.get_column(event_column).to_list()
    ]
    if not times:
        return {"min": None, "max": None}
    return {"min": min(times).isoformat(), "max": max(times).isoformat()}


def _month_bounds(month: str) -> tuple[datetime, datetime]:
    year, month_number = map(int, month.split("-"))
    start = datetime(year, month_number, 1, tzinfo=UTC)
    end = start + timedelta(days=monthrange(year, month_number)[1])
    return start, end


def _timestamps(values: list[datetime]) -> tuple[str, ...]:
    return tuple(value.isoformat() for value in values[:_MAX_ISSUE_TIMESTAMPS])


def _relative_path(path: Path, data_root: Path) -> str:
    return path.resolve().relative_to(data_root.resolve().parent).as_posix()


def _partition_path(partition: _LoadedPartition) -> str:
    parts = partition.path.parts
    try:
        data_index = parts.index("data")
    except ValueError:
        return partition.path.as_posix()
    return Path(*parts[data_index:]).as_posix()


def _contract(data_type: StandardDataType) -> StandardDataContract:
    return {
        StandardDataType.TRADE_KLINES: TRADE_KLINE_CONTRACT,
        StandardDataType.MARK_PRICE_KLINES: MARK_PRICE_KLINE_CONTRACT,
        StandardDataType.FUNDING_RATES: FUNDING_RATE_CONTRACT,
        StandardDataType.INSTRUMENTS: INSTRUMENT_CONTRACT,
    }[data_type]


def _event_column(data_type: StandardDataType) -> str:
    return {
        StandardDataType.TRADE_KLINES: "open_time",
        StandardDataType.MARK_PRICE_KLINES: "open_time",
        StandardDataType.FUNDING_RATES: "funding_time",
        StandardDataType.INSTRUMENTS: "observed_at",
    }[data_type]
