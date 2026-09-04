"""数据下载、规范化、存储与质量校验。"""

from quant.data.aggregation import (
    AggregatedPartitionResult,
    IncrementalKlineAggregator,
    aggregate_kline_frame,
    compare_kline_frames,
    publish_aggregated_partition,
)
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
from quant.data.dataset_manifest import (
    DatasetManifest,
    DatasetPartition,
    DatasetPublicationResult,
    DatasetQualityReference,
    DatasetVerificationResult,
    VerifiedDataset,
    load_verified_dataset,
    publish_usdm_dataset,
    resolve_dataset_alias,
    verify_dataset,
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
from quant.data.usdm_sources import (
    UsdmRawDownloadResult,
    download_usdm_native_5m,
    download_usdm_raw_month,
)

__all__ = [
    "CONTRACT_VERSIONS",
    "AggregatedPartitionResult",
    "IncrementalKlineAggregator",
    "aggregate_kline_frame",
    "compare_kline_frames",
    "METADATA_CONTRACTS",
    "PartitionSummary",
    "QualityIssue",
    "QualityReportResult",
    "QualityRuleResult",
    "STANDARD_CONTRACTS",
    "StandardizationResult",
    "DataQualityReport",
    "DatasetManifest",
    "DatasetPartition",
    "DatasetPublicationResult",
    "DatasetQualityReference",
    "DatasetVerificationResult",
    "VerifiedDataset",
    "StandardDataContract",
    "StandardDataType",
    "UsdmDataPaths",
    "UsdmQualityReport",
    "UsdmRawDownloadResult",
    "dataframe_from_rows",
    "download_day",
    "download_month",
    "download_usdm_native_5m",
    "download_usdm_raw_month",
    "normalize_funding_rate_history",
    "normalize_instrument_snapshot",
    "normalize_kline_archive",
    "normalize_open_interest_history",
    "load_verified_dataset",
    "publish_usdm_dataset",
    "publish_aggregated_partition",
    "resolve_dataset_alias",
    "standardize_usdm_month",
    "validate_ohlcv",
    "validate_standard_frame",
    "validate_usdm_month",
    "verify_dataset",
]
