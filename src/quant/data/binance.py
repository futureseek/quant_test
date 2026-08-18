"""Binance 公共月度 K 线数据的下载与规范化。"""

from __future__ import annotations

import csv
import hashlib
import io
import json
from dataclasses import asdict, dataclass
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Literal, cast
from urllib.request import Request, urlopen

import polars as pl

from quant.data.quality import DataQualityReport, validate_ohlcv

BASE_URL = "https://data.binance.vision/data/spot/monthly/klines"
DAILY_BASE_URL = "https://data.binance.vision/data/spot/daily/klines"
KLINE_COLUMNS = [
    "open_time",
    "open",
    "high",
    "low",
    "close",
    "volume",
    "close_time",
    "quote_volume",
    "trade_count",
    "taker_buy_base_volume",
    "taker_buy_quote_volume",
    "ignore",
]


@dataclass(frozen=True)
class DownloadResult:
    """一次 K 线数据下载、验证及写入的结果。"""

    url: str
    parquet_path: Path
    metadata_path: Path
    sha256: str
    quality: DataQualityReport


def build_monthly_url(symbol: str, interval: str, month: str) -> str:
    """构造 Binance 现货月度 K 线 ZIP 的 URL。"""
    validate_month(month)
    normalized_symbol = symbol.upper()
    return f"{BASE_URL}/{normalized_symbol}/{interval}/{normalized_symbol}-{interval}-{month}.zip"


def build_daily_url(symbol: str, interval: str, trading_day: str) -> str:
    """构造 Binance 现货单日 K 线 ZIP 的 URL。"""
    validate_day(trading_day)
    normalized_symbol = symbol.upper()
    return (
        f"{DAILY_BASE_URL}/{normalized_symbol}/{interval}/"
        f"{normalized_symbol}-{interval}-{trading_day}.zip"
    )


def validate_month(month: str) -> None:
    """验证 YYYY-MM 格式的月份。"""
    try:
        datetime.strptime(month, "%Y-%m")
    except ValueError as error:
        raise ValueError("month 必须为 YYYY-MM 格式") from error


def validate_day(trading_day: str) -> None:
    """验证 YYYY-MM-DD 格式的交易日。"""
    try:
        date.fromisoformat(trading_day)
    except ValueError as error:
        raise ValueError("trading_day 必须为 YYYY-MM-DD 格式") from error


def fetch_bytes(url: str, timeout_seconds: float = 30.0) -> bytes:
    """下载公开文件，不需要 API 凭证。"""
    request = Request(url, headers={"User-Agent": "quant-research/0.1"})
    with urlopen(request, timeout=timeout_seconds) as response:  # noqa: S310
        return cast(bytes, response.read())


def expected_sha256(checksum_contents: bytes) -> str:
    """从 Binance 的 .CHECKSUM 文件读取 SHA-256 值。"""
    row = next(csv.reader(io.StringIO(checksum_contents.decode("utf-8")), delimiter=" "))
    checksum = row[0].strip().lower()
    if len(checksum) != 64 or any(character not in "0123456789abcdef" for character in checksum):
        raise ValueError(".CHECKSUM 文件不包含有效的 SHA-256 值")
    return checksum


def verify_sha256(contents: bytes, expected: str) -> str:
    """验证下载内容，并返回其 SHA-256。"""
    actual = hashlib.sha256(contents).hexdigest()
    if actual != expected:
        raise ValueError(f"SHA-256 校验失败：期望 {expected}，实际 {actual}")
    return actual


def parse_klines_csv(contents: bytes, symbol: str, interval: str) -> pl.DataFrame:
    """将归档 CSV 转为带 UTC 时间戳的标准化 K 线表。"""
    first_line = contents.splitlines()[0].decode("utf-8").lower()
    has_header = first_line.startswith("open time") or first_line.startswith("open_time")
    frame = pl.read_csv(
        io.BytesIO(contents),
        has_header=has_header,
        new_columns=None if has_header else KLINE_COLUMNS,
    )
    if has_header:
        frame = frame.rename(dict(zip(frame.columns, KLINE_COLUMNS, strict=True)))

    maximum_open_time = frame.get_column("open_time").max()
    if not isinstance(maximum_open_time, int):
        raise ValueError("open_time 必须包含整数时间戳")
    time_unit: Literal["us", "ms"] = "us" if maximum_open_time >= 10**15 else "ms"
    return frame.select(
        pl.lit(symbol.upper()).alias("symbol"),
        pl.lit(interval).alias("interval"),
        pl.from_epoch(pl.col("open_time").cast(pl.Int64), time_unit=time_unit)
        .dt.replace_time_zone("UTC")
        .alias("open_time"),
        pl.from_epoch(pl.col("close_time").cast(pl.Int64), time_unit=time_unit)
        .dt.replace_time_zone("UTC")
        .alias("close_time"),
        pl.col("open").cast(pl.Float64),
        pl.col("high").cast(pl.Float64),
        pl.col("low").cast(pl.Float64),
        pl.col("close").cast(pl.Float64),
        pl.col("volume").cast(pl.Float64),
        pl.col("quote_volume").cast(pl.Float64),
        pl.col("trade_count").cast(pl.Int64),
        pl.col("taker_buy_base_volume").cast(pl.Float64),
        pl.col("taker_buy_quote_volume").cast(pl.Float64),
    ).sort("open_time")


def output_paths(output_dir: Path, symbol: str, interval: str, month: str) -> tuple[Path, Path]:
    """返回按交易对、周期和月份分区的数据与元数据路径。"""
    year, month_number = month.split("-")
    partition = output_dir / symbol.upper() / storage_interval(interval) / year / month_number
    return partition / "klines.parquet", partition / "metadata.json"


def daily_output_paths(
    output_dir: Path, symbol: str, interval: str, trading_day: str
) -> tuple[Path, Path]:
    """返回按交易日分区的数据与元数据路径。"""
    validate_day(trading_day)
    year, month, day = trading_day.split("-")
    partition = output_dir / symbol.upper() / storage_interval(interval) / year / month / day
    return partition / "klines.parquet", partition / "metadata.json"


def storage_interval(interval: str) -> str:
    """将 Binance 周期转为紧凑的目录名，例如 5m 转为 m5。"""
    if interval.endswith("m") and interval[:-1].isdigit():
        return f"m{interval[:-1]}"
    if interval.endswith("h") and interval[:-1].isdigit():
        return f"h{interval[:-1]}"
    if interval.endswith("d") and interval[:-1].isdigit():
        return f"d{interval[:-1]}"
    return interval


def download_month(
    symbol: str,
    interval: str,
    month: str,
    output_dir: Path,
    timeout_seconds: float = 30.0,
) -> DownloadResult:
    """下载、校验、标准化并写入一个自然月的现货 K 线数据。"""
    url = build_monthly_url(symbol, interval, month)
    archive = fetch_bytes(url, timeout_seconds)
    checksum = expected_sha256(fetch_bytes(f"{url}.CHECKSUM", timeout_seconds))
    sha256 = verify_sha256(archive, checksum)

    import zipfile

    with zipfile.ZipFile(io.BytesIO(archive)) as zip_file:
        csv_names = [name for name in zip_file.namelist() if name.endswith(".csv")]
        if len(csv_names) != 1:
            raise ValueError("归档中应恰好包含一个 CSV 文件")
        frame = parse_klines_csv(zip_file.read(csv_names[0]), symbol, interval)

    quality = validate_ohlcv(frame)
    if not quality.is_valid:
        raise ValueError(f"数据质量检查失败：{quality}")

    parquet_path, metadata_path = output_paths(output_dir, symbol, interval, month)
    parquet_path.parent.mkdir(parents=True, exist_ok=True)
    frame.write_parquet(parquet_path)
    metadata = {
        "source_url": url,
        "downloaded_at": datetime.now(UTC).isoformat(),
        "sha256": sha256,
        "symbol": symbol.upper(),
        "interval": interval,
        "month": month,
        "row_count": frame.height,
        "quality": asdict(quality),
    }
    metadata_path.write_text(json.dumps(metadata, ensure_ascii=False, indent=2), encoding="utf-8")
    return DownloadResult(url, parquet_path, metadata_path, sha256, quality)


def download_day(
    symbol: str,
    interval: str,
    trading_day: str,
    output_dir: Path,
    timeout_seconds: float = 30.0,
) -> DownloadResult:
    """下载、校验、标准化并写入一个完整交易日的现货 K 线数据。"""
    url = build_daily_url(symbol, interval, trading_day)
    archive = fetch_bytes(url, timeout_seconds)
    checksum = expected_sha256(fetch_bytes(f"{url}.CHECKSUM", timeout_seconds))
    sha256 = verify_sha256(archive, checksum)

    import zipfile

    with zipfile.ZipFile(io.BytesIO(archive)) as zip_file:
        csv_names = [name for name in zip_file.namelist() if name.endswith(".csv")]
        if len(csv_names) != 1:
            raise ValueError("归档中应恰好包含一个 CSV 文件")
        frame = parse_klines_csv(zip_file.read(csv_names[0]), symbol, interval)

    quality = validate_ohlcv(frame)
    if not quality.is_valid:
        raise ValueError(f"数据质量检查失败：{quality}")

    parquet_path, metadata_path = daily_output_paths(output_dir, symbol, interval, trading_day)
    parquet_path.parent.mkdir(parents=True, exist_ok=True)
    frame.write_parquet(parquet_path)
    metadata = {
        "source_url": url,
        "downloaded_at": datetime.now(UTC).isoformat(),
        "sha256": sha256,
        "symbol": symbol.upper(),
        "interval": interval,
        "trading_day": trading_day,
        "row_count": frame.height,
        "quality": asdict(quality),
    }
    metadata_path.write_text(json.dumps(metadata, ensure_ascii=False, indent=2), encoding="utf-8")
    return DownloadResult(url, parquet_path, metadata_path, sha256, quality)
