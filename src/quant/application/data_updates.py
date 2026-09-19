"""Controlled Binance USD-M monthly data update orchestration."""

from __future__ import annotations

import re
from calendar import monthrange
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from quant.data.dataset_manifest import (
    DatasetPublicationResult,
    DatasetVerificationResult,
    publish_usdm_dataset,
    verify_dataset,
)
from quant.data.standardization import StandardizationResult, standardize_usdm_month
from quant.data.usdm_quality import PASSED, QualityReportResult, validate_usdm_month
from quant.data.usdm_sources import UsdmRawDownloadResult, download_usdm_raw_month

_IDENTIFIER_PATTERN = re.compile(r"[a-z0-9][a-z0-9._-]{0,99}")
_ALLOWED_SYMBOLS = frozenset({"BTCUSDT"})


@dataclass(frozen=True, slots=True)
class DataUpdateRequest:
    """The only data mutation accepted by the first control-console release."""

    symbol: str
    month: str
    alias: str
    universe_id: str = "single-btc-v1"

    def __post_init__(self) -> None:
        if self.symbol not in _ALLOWED_SYMBOLS:
            raise ValueError("首版数据更新仅允许 BTCUSDT")
        try:
            parsed = datetime.strptime(self.month, "%Y-%m")
        except ValueError as error:
            raise ValueError("month 必须为 YYYY-MM 格式") from error
        if parsed.strftime("%Y-%m") != self.month:
            raise ValueError("month 必须为 YYYY-MM 格式")
        for name, value in (("alias", self.alias), ("universe_id", self.universe_id)):
            if _IDENTIFIER_PATTERN.fullmatch(value) is None:
                raise ValueError(f"{name} 必须是安全的本地标识符")


@dataclass(frozen=True, slots=True)
class DataUpdatePreview:
    exchange: str
    market_type: str
    symbol: str
    interval: str
    month: str
    calendar_days: int
    raw_source_count: int
    data_types: tuple[str, ...]
    raw_target: Path
    processed_target: Path
    dataset_target: Path


@dataclass(frozen=True, slots=True)
class DataUpdateResult:
    dataset_id: str
    manifest_path: Path
    quality_report_path: Path
    alias_path: Path
    partition_count: int
    row_count: int
    warning_count: int
    reused: bool

    @property
    def artifacts(self) -> Mapping[str, Path]:
        return {
            "manifest": self.manifest_path,
            "quality_report": self.quality_report_path,
            "alias": self.alias_path,
        }


class UsdmDataUpdateService:
    """Run download, standardization, quality, publication, and verification in order."""

    def __init__(
        self,
        data_root: Path,
        *,
        downloader: Callable[..., UsdmRawDownloadResult] = download_usdm_raw_month,
        standardizer: Callable[..., StandardizationResult] = standardize_usdm_month,
        quality_validator: Callable[..., QualityReportResult] = validate_usdm_month,
        publisher: Callable[..., DatasetPublicationResult] = publish_usdm_dataset,
        verifier: Callable[..., DatasetVerificationResult] = verify_dataset,
    ) -> None:
        self._data_root = data_root.resolve()
        self._downloader = downloader
        self._standardizer = standardizer
        self._quality_validator = quality_validator
        self._publisher = publisher
        self._verifier = verifier

    def preview(self, request: DataUpdateRequest) -> DataUpdatePreview:
        year, month = request.month.split("-")
        return DataUpdatePreview(
            exchange="binance",
            market_type="usdm_perpetual",
            symbol=request.symbol,
            interval="1m",
            month=request.month,
            calendar_days=monthrange(int(year), int(month))[1],
            raw_source_count=5,
            data_types=(
                "trade_klines",
                "mark_price_klines",
                "funding_rates",
                "instruments",
            ),
            raw_target=self._data_root / "raw" / "binance" / "usdm",
            processed_target=self._data_root / "processed" / "binance" / "usdm",
            dataset_target=self._data_root / "metadata" / "datasets",
        )

    def update(self, request: DataUpdateRequest) -> DataUpdateResult:
        self._downloader(
            data_root=self._data_root,
            symbol=request.symbol,
            interval="1m",
            month=request.month,
        )
        self._standardizer(
            data_root=self._data_root,
            symbol=request.symbol,
            interval="1m",
            month=request.month,
        )
        quality = self._quality_validator(
            data_root=self._data_root,
            symbol=request.symbol,
            interval="1m",
            month=request.month,
        )
        if quality.report.status != PASSED or quality.report.blocking_issue_count != 0:
            raise ValueError("数据质量检查未通过，拒绝发布 verified dataset")
        publication = self._publisher(
            data_root=self._data_root,
            symbol=request.symbol,
            interval="1m",
            month=request.month,
            universe_id=request.universe_id,
            alias=request.alias,
            quality_report_path=quality.path,
        )
        verification = self._verifier(
            data_root=self._data_root,
            dataset_id=publication.manifest.dataset_id,
        )
        return DataUpdateResult(
            dataset_id=verification.dataset_id,
            manifest_path=verification.manifest_path,
            quality_report_path=quality.path,
            alias_path=publication.alias_path,
            partition_count=verification.partition_count,
            row_count=verification.row_count,
            warning_count=verification.warning_count,
            reused=publication.reused,
        )
