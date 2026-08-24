"""数据下载、规范化、存储与质量校验。"""

from quant.data.binance import download_day, download_month
from quant.data.contracts import (
    CONTRACT_VERSIONS,
    METADATA_CONTRACTS,
    STANDARD_CONTRACTS,
    StandardDataContract,
    StandardDataType,
    dataframe_from_rows,
    validate_standard_frame,
)
from quant.data.paths import UsdmDataPaths
from quant.data.quality import DataQualityReport, validate_ohlcv
from quant.data.standardization import (
    PartitionSummary,
    StandardizationResult,
    normalize_funding_rate_history,
    normalize_instrument_snapshot,
    normalize_kline_archive,
    normalize_open_interest_history,
    standardize_usdm_month,
)
from quant.data.usdm_quality import (
    QualityIssue,
    QualityReportResult,
    QualityRuleResult,
    UsdmQualityReport,
    validate_usdm_month,
)
from quant.data.usdm_sources import UsdmRawDownloadResult, download_usdm_raw_month

__all__ = [
    "CONTRACT_VERSIONS",
    "METADATA_CONTRACTS",
    "PartitionSummary",
    "QualityIssue",
    "QualityReportResult",
    "QualityRuleResult",
    "STANDARD_CONTRACTS",
    "StandardizationResult",
    "DataQualityReport",
    "StandardDataContract",
    "StandardDataType",
    "UsdmDataPaths",
    "UsdmQualityReport",
    "UsdmRawDownloadResult",
    "dataframe_from_rows",
    "download_day",
    "download_month",
    "download_usdm_raw_month",
    "normalize_funding_rate_history",
    "normalize_instrument_snapshot",
    "normalize_kline_archive",
    "normalize_open_interest_history",
    "standardize_usdm_month",
    "validate_ohlcv",
    "validate_standard_frame",
    "validate_usdm_month",
]
