"""OHLCV 数据的基础质量检查。"""

from dataclasses import dataclass

import polars as pl

from quant.data.contracts import QUALITY_REPORT_VERSION

REQUIRED_OHLCV_COLUMNS = {
    "open_time",
    "open",
    "high",
    "low",
    "close",
    "volume",
}


@dataclass(frozen=True)
class DataQualityReport:
    """基础数据质量检查的可序列化结果。"""

    row_count: int
    duplicate_timestamps: int
    null_values: int
    invalid_price_rows: int
    is_valid: bool
    schema_version: int = QUALITY_REPORT_VERSION


def validate_ohlcv(frame: pl.DataFrame) -> DataQualityReport:
    """检查 OHLCV 必需字段、重复时间、空值和不合理价格范围。"""
    missing = REQUIRED_OHLCV_COLUMNS.difference(frame.columns)
    if missing:
        missing_text = ", ".join(sorted(missing))
        raise ValueError(f"OHLCV 数据缺少必需字段：{missing_text}")

    duplicate_timestamps = frame.height - frame.unique(subset=["open_time"]).height
    null_values = int(frame.null_count().sum_horizontal().sum())
    invalid_price_rows = frame.filter(
        (pl.col("open") <= 0)
        | (pl.col("high") <= 0)
        | (pl.col("low") <= 0)
        | (pl.col("close") <= 0)
        | (pl.col("volume") < 0)
        | (pl.col("high") < pl.max_horizontal("open", "close", "low"))
        | (pl.col("low") > pl.min_horizontal("open", "close", "high"))
    ).height
    is_valid = duplicate_timestamps == 0 and null_values == 0 and invalid_price_rows == 0
    return DataQualityReport(
        row_count=frame.height,
        duplicate_timestamps=duplicate_timestamps,
        null_values=null_values,
        invalid_price_rows=invalid_price_rows,
        is_valid=is_valid,
    )
