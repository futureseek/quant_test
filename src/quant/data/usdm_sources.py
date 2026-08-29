"""Binance USD-M raw archive and exchange-info source adapters."""

from __future__ import annotations

import csv
import io
import re
import zipfile
from calendar import monthrange
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

from quant.data.binance import validate_month
from quant.data.contracts import StandardDataType
from quant.data.paths import UsdmDataPaths
from quant.data.raw_artifacts import (
    ArtifactFetcher,
    RawArtifactResult,
    fetch_http_artifact,
    publish_archive,
    publish_json_snapshot,
)

PUBLIC_ARCHIVE_BASE_URL = "https://data.binance.vision/data/futures/um/monthly"
EXCHANGE_INFO_URL = "https://fapi.binance.com/fapi/v1/exchangeInfo"
FUNDING_RATE_HISTORY_URL = "https://fapi.binance.com/fapi/v1/fundingRate"

KLINE_COLUMNS = (
    "open_time",
    "open",
    "high",
    "low",
    "close",
    "volume",
    "close_time",
    "quote_volume",
    "count",
    "taker_buy_volume",
    "taker_buy_quote_volume",
    "ignore",
)
FUNDING_RATE_COLUMNS = ("calc_time", "funding_interval_hours", "last_funding_rate")
_SYMBOL_PATTERN = re.compile(r"[A-Z0-9]+")


@dataclass(frozen=True, slots=True)
class UsdmRawDownloadResult:
    """The raw inputs required before DATA-003 normalization."""

    trade_klines: RawArtifactResult
    mark_price_klines: RawArtifactResult
    funding_rates: RawArtifactResult
    funding_rate_history: RawArtifactResult
    exchange_info: RawArtifactResult


def download_usdm_native_5m(
    *,
    data_root: Path,
    symbol: str = "BTCUSDT",
    month: str = "2026-07",
    timeout_seconds: float = 60.0,
    max_attempts: int = 3,
    fetcher: ArtifactFetcher = fetch_http_artifact,
) -> RawArtifactResult:
    """Download the checksummed native 5m archive used only for comparison."""
    validate_month(month)
    normalized = symbol.upper()
    if _SYMBOL_PATTERN.fullmatch(normalized) is None:
        raise ValueError("symbol must be an uppercase Binance identifier")
    filename = f"{normalized}-5m-{month}.zip"
    url = f"{PUBLIC_ARCHIVE_BASE_URL}/klines/{normalized}/5m/{filename}"
    year, month_number = month.split("-")
    return publish_archive(
        destination=UsdmDataPaths(data_root).raw_directory(StandardDataType.TRADE_KLINES)
        / normalized
        / "5m"
        / year
        / month_number,
        archive_filename=filename,
        source_url=url,
        checksum_url=f"{url}.CHECKSUM",
        observation_cutoff=_month_cutoff(month).isoformat(),
        inspect_archive=lambda contents: inspect_csv_archive(
            contents,
            expected_filename=filename.removesuffix(".zip") + ".csv",
            expected_columns=KLINE_COLUMNS,
        ),
        fetcher=fetcher,
        timeout_seconds=timeout_seconds,
        max_attempts=max_attempts,
    )


def build_trade_kline_archive_url(symbol: str, interval: str, month: str) -> str:
    normalized = _validate_source_parameters(symbol, interval, month)
    filename = f"{normalized}-{interval}-{month}.zip"
    return f"{PUBLIC_ARCHIVE_BASE_URL}/klines/{normalized}/{interval}/{filename}"


def build_mark_price_kline_archive_url(symbol: str, interval: str, month: str) -> str:
    normalized = _validate_source_parameters(symbol, interval, month)
    filename = f"{normalized}-{interval}-{month}.zip"
    return f"{PUBLIC_ARCHIVE_BASE_URL}/markPriceKlines/{normalized}/{interval}/{filename}"


def build_funding_rate_archive_url(symbol: str, month: str) -> str:
    normalized = _validate_source_parameters(symbol, "1m", month)
    filename = f"{normalized}-fundingRate-{month}.zip"
    return f"{PUBLIC_ARCHIVE_BASE_URL}/fundingRate/{normalized}/{filename}"


def build_funding_rate_history_url(symbol: str, month: str) -> str:
    """Build the bounded public REST query that supplies exact funding mark prices."""
    normalized = _validate_source_parameters(symbol, "1m", month)
    start = _month_start(month)
    end = _month_cutoff(month)
    query = urlencode(
        {
            "symbol": normalized,
            "startTime": _epoch_milliseconds(start),
            "endTime": _epoch_milliseconds(end),
            "limit": 1000,
        }
    )
    return f"{FUNDING_RATE_HISTORY_URL}?{query}"


def inspect_csv_archive(
    contents: bytes, *, expected_filename: str, expected_columns: tuple[str, ...]
) -> dict[str, object]:
    """Require exactly one non-empty CSV with the official header and row width."""
    try:
        with zipfile.ZipFile(io.BytesIO(contents)) as archive:
            csv_names = [name for name in archive.namelist() if name.lower().endswith(".csv")]
            if len(csv_names) != 1:
                raise ValueError("归档中应恰好包含一个 CSV 文件")
            if csv_names[0] != expected_filename:
                raise ValueError(
                    f"归档 CSV 文件名错误：期望 {expected_filename}，实际 {csv_names[0]}"
                )
            csv_contents = archive.read(csv_names[0])
    except zipfile.BadZipFile as error:
        raise ValueError("下载内容不是有效 ZIP 归档") from error

    try:
        rows = csv.reader(io.StringIO(csv_contents.decode("utf-8-sig")))
        header = tuple(next(rows))
    except (UnicodeDecodeError, StopIteration) as error:
        raise ValueError("归档 CSV 为空或不是 UTF-8") from error
    if header != expected_columns:
        raise ValueError(f"归档 CSV 字段错误：期望 {expected_columns}，实际 {header}")
    row_count = 0
    for row in rows:
        if len(row) != len(expected_columns):
            raise ValueError(f"归档 CSV 第 {row_count + 2} 行字段数量错误")
        row_count += 1
    if row_count == 0:
        raise ValueError("归档 CSV 没有数据行")
    return {"csv_filename": expected_filename, "columns": list(header), "row_count": row_count}


def validate_exchange_info(payload: Any, symbol: str) -> dict[str, object]:
    """Validate the minimum raw exchangeInfo structure for one requested symbol."""
    if not isinstance(payload, dict) or not isinstance(payload.get("symbols"), list):
        raise ValueError("exchangeInfo 缺少 symbols 数组")
    matching = [
        item
        for item in payload["symbols"]
        if isinstance(item, dict) and item.get("symbol") == symbol
    ]
    if len(matching) != 1:
        raise ValueError(f"exchangeInfo 中应恰好包含一个 {symbol}")
    instrument = matching[0]
    required = {
        "symbol",
        "status",
        "contractType",
        "baseAsset",
        "quoteAsset",
        "marginAsset",
        "orderTypes",
        "filters",
    }
    missing = required.difference(instrument)
    if missing:
        raise ValueError(f"exchangeInfo 标的缺少字段：{sorted(missing)}")
    if not isinstance(instrument["orderTypes"], list) or not isinstance(
        instrument["filters"], list
    ):
        raise ValueError("exchangeInfo orderTypes/filters 必须是数组")
    return {
        "requested_symbol": symbol,
        "status": instrument["status"],
        "contract_type": instrument["contractType"],
        "server_time": payload.get("serverTime"),
        "symbol_count": len(payload["symbols"]),
    }


def validate_funding_rate_history(payload: Any, symbol: str, month: str) -> dict[str, object]:
    """Validate one complete monthly funding history REST response."""
    normalized = _validate_source_parameters(symbol, "1m", month)
    if not isinstance(payload, list) or not payload:
        raise ValueError("fundingRate REST 响应必须是非空数组")
    start_ms = _epoch_milliseconds(_month_start(month))
    end_ms = _epoch_milliseconds(_month_cutoff(month))
    times: list[int] = []
    for index, item in enumerate(payload):
        if not isinstance(item, dict):
            raise ValueError(f"fundingRate REST 第 {index + 1} 项必须是对象")
        required = {"symbol", "fundingRate", "fundingTime", "markPrice"}
        missing = required.difference(item)
        if missing:
            raise ValueError(f"fundingRate REST 第 {index + 1} 项缺少字段：{sorted(missing)}")
        if item["symbol"] != normalized:
            raise ValueError(f"fundingRate REST 包含非目标标的：{item['symbol']}")
        if not isinstance(item["fundingRate"], str) or not isinstance(item["markPrice"], str):
            raise ValueError("fundingRate/markPrice 必须保留为原始字符串")
        if not isinstance(item["fundingTime"], int):
            raise ValueError("fundingTime 必须是整数时间戳")
        if not start_ms <= item["fundingTime"] <= end_ms:
            raise ValueError("fundingRate REST 包含请求月份之外的事件")
        times.append(item["fundingTime"])
    if times != sorted(times) or len(times) != len(set(times)):
        raise ValueError("fundingRate REST 事件必须按时间升序且无重复")
    return {
        "requested_symbol": normalized,
        "month": month,
        "row_count": len(payload),
        "min_funding_time": min(times),
        "max_funding_time": max(times),
    }


def download_usdm_raw_month(
    *,
    data_root: Path,
    symbol: str = "BTCUSDT",
    interval: str = "1m",
    month: str = "2026-07",
    timeout_seconds: float = 60.0,
    max_attempts: int = 3,
    fetcher: ArtifactFetcher = fetch_http_artifact,
    downloaded_at: datetime | None = None,
) -> UsdmRawDownloadResult:
    """Download the controlled four-source USD-M raw monthly input set."""
    normalized = _validate_source_parameters(symbol, interval, month)
    if downloaded_at is not None and (
        downloaded_at.tzinfo is None or downloaded_at.utcoffset() is None
    ):
        raise ValueError("downloaded_at 必须包含 UTC 时区")
    observed_at = datetime.now(UTC) if downloaded_at is None else downloaded_at.astimezone(UTC)
    cutoff = _month_cutoff(month).isoformat()
    paths = UsdmDataPaths(data_root)
    year, month_number = month.split("-")

    trade_filename = f"{normalized}-{interval}-{month}.zip"
    trade_url = build_trade_kline_archive_url(normalized, interval, month)
    trade = publish_archive(
        destination=paths.raw_directory(StandardDataType.TRADE_KLINES)
        / normalized
        / interval
        / year
        / month_number,
        archive_filename=trade_filename,
        source_url=trade_url,
        checksum_url=f"{trade_url}.CHECKSUM",
        observation_cutoff=cutoff,
        inspect_archive=lambda contents: inspect_csv_archive(
            contents,
            expected_filename=trade_filename.removesuffix(".zip") + ".csv",
            expected_columns=KLINE_COLUMNS,
        ),
        fetcher=fetcher,
        timeout_seconds=timeout_seconds,
        max_attempts=max_attempts,
        downloaded_at=observed_at,
    )

    mark_filename = f"{normalized}-{interval}-{month}.zip"
    mark_url = build_mark_price_kline_archive_url(normalized, interval, month)
    mark = publish_archive(
        destination=paths.raw_directory(StandardDataType.MARK_PRICE_KLINES)
        / normalized
        / interval
        / year
        / month_number,
        archive_filename=mark_filename,
        source_url=mark_url,
        checksum_url=f"{mark_url}.CHECKSUM",
        observation_cutoff=cutoff,
        inspect_archive=lambda contents: inspect_csv_archive(
            contents,
            expected_filename=mark_filename.removesuffix(".zip") + ".csv",
            expected_columns=KLINE_COLUMNS,
        ),
        fetcher=fetcher,
        timeout_seconds=timeout_seconds,
        max_attempts=max_attempts,
        downloaded_at=observed_at,
    )

    funding_filename = f"{normalized}-fundingRate-{month}.zip"
    funding_url = build_funding_rate_archive_url(normalized, month)
    funding = publish_archive(
        destination=paths.raw_directory(StandardDataType.FUNDING_RATES)
        / normalized
        / year
        / month_number,
        archive_filename=funding_filename,
        source_url=funding_url,
        checksum_url=f"{funding_url}.CHECKSUM",
        observation_cutoff=cutoff,
        inspect_archive=lambda contents: inspect_csv_archive(
            contents,
            expected_filename=funding_filename.removesuffix(".zip") + ".csv",
            expected_columns=FUNDING_RATE_COLUMNS,
        ),
        fetcher=fetcher,
        timeout_seconds=timeout_seconds,
        max_attempts=max_attempts,
        downloaded_at=observed_at,
    )

    funding_history_url = build_funding_rate_history_url(normalized, month)
    funding_history = publish_json_snapshot(
        destination=paths.raw_directory(StandardDataType.FUNDING_RATES)
        / normalized
        / year
        / month_number
        / "rest",
        filename="fundingRateHistory.json",
        source_url=funding_history_url,
        observation_cutoff=cutoff,
        validate_payload=lambda payload: validate_funding_rate_history(payload, normalized, month),
        fetcher=fetcher,
        timeout_seconds=timeout_seconds,
        max_attempts=max_attempts,
        downloaded_at=observed_at,
    )

    observation_date = observed_at.strftime("%Y/%m/%d")
    exchange_info = publish_json_snapshot(
        destination=paths.raw_directory(StandardDataType.INSTRUMENTS) / observation_date,
        filename="exchangeInfo.json",
        source_url=EXCHANGE_INFO_URL,
        observation_cutoff=observed_at.isoformat(),
        validate_payload=lambda payload: validate_exchange_info(payload, normalized),
        fetcher=fetcher,
        timeout_seconds=timeout_seconds,
        max_attempts=max_attempts,
        downloaded_at=observed_at,
    )
    return UsdmRawDownloadResult(trade, mark, funding, funding_history, exchange_info)


def _validate_source_parameters(symbol: str, interval: str, month: str) -> str:
    validate_month(month)
    normalized = symbol.upper()
    if _SYMBOL_PATTERN.fullmatch(normalized) is None:
        raise ValueError("symbol 必须是 Binance 大写字母数字标的")
    if interval != "1m":
        raise ValueError("DATA-002 受控下载只支持 1m")
    return normalized


def _month_cutoff(month: str) -> datetime:
    year, month_number = map(int, month.split("-"))
    return datetime(
        year,
        month_number,
        monthrange(year, month_number)[1],
        23,
        59,
        59,
        999999,
        tzinfo=UTC,
    )


def _month_start(month: str) -> datetime:
    year, month_number = map(int, month.split("-"))
    return datetime(year, month_number, 1, tzinfo=UTC)


def _epoch_milliseconds(timestamp: datetime) -> int:
    epoch = datetime(1970, 1, 1, tzinfo=UTC)
    delta = timestamp - epoch
    return delta // timedelta(milliseconds=1)
