"""Path isolation for Binance USD-M raw, processed and metadata layers."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from quant.data.contracts import StandardDataType

_RAW_SUBDIRECTORIES = {
    StandardDataType.TRADE_KLINES: "klines",
    StandardDataType.MARK_PRICE_KLINES: "mark_price_klines",
    StandardDataType.FUNDING_RATES: "funding_rates",
    StandardDataType.INSTRUMENTS: "exchange_info",
    StandardDataType.OPEN_INTEREST: "open_interest",
}

_PROCESSED_SUBDIRECTORIES = {
    StandardDataType.TRADE_KLINES: "klines_1m",
    StandardDataType.MARK_PRICE_KLINES: "mark_price_klines_1m",
    StandardDataType.FUNDING_RATES: "funding_rates",
    StandardDataType.INSTRUMENTS: "instruments",
    StandardDataType.OPEN_INTEREST: "open_interest_5m",
}

_ALL_PROCESSED_SUBDIRECTORIES = (
    "klines_1m",
    "klines_5m",
    "klines_15m",
    "klines_1h",
    "mark_price_klines_1m",
    "mark_price_klines_5m",
    "mark_price_klines_15m",
    "mark_price_klines_1h",
    "funding_rates",
    "open_interest_5m",
    "instruments",
)


@dataclass(frozen=True, slots=True)
class UsdmDataPaths:
    """All formal USD-M paths rooted below an explicit data directory."""

    data_root: Path

    @property
    def raw_root(self) -> Path:
        return self.data_root / "raw" / "binance" / "usdm"

    @property
    def processed_root(self) -> Path:
        return self.data_root / "processed" / "binance" / "usdm"

    @property
    def metadata_root(self) -> Path:
        return self.data_root / "metadata"

    @property
    def raw_universe_observations_root(self) -> Path:
        return self.raw_root / "universe_observations"

    @property
    def processed_universe_observations_root(self) -> Path:
        return self.processed_root / "universe_observations"

    def raw_directory(self, data_type: StandardDataType) -> Path:
        return self.raw_root / _RAW_SUBDIRECTORIES[data_type]

    def processed_directory(self, data_type: StandardDataType) -> Path:
        return self.processed_root / _PROCESSED_SUBDIRECTORIES[data_type]

    def metadata_directory(self, category: str) -> Path:
        if category not in {"datasets", "quality", "universes"}:
            raise ValueError(f"未知 metadata 目录：{category}")
        return self.metadata_root / category

    def initialize(self) -> tuple[Path, ...]:
        """Create only the formal USD-M and metadata directory tree."""
        directories = tuple(
            self.raw_directory(data_type) for data_type in StandardDataType
        ) + tuple(self.processed_root / name for name in _ALL_PROCESSED_SUBDIRECTORIES)
        directories += tuple(
            self.metadata_directory(category) for category in ("datasets", "quality", "universes")
        )
        directories += (
            self.raw_universe_observations_root,
            self.processed_universe_observations_root,
        )
        for directory in directories:
            directory.mkdir(parents=True, exist_ok=True)
        return directories

    def discover_raw_files(
        self, data_type: StandardDataType, *, suffix: str | None = None
    ) -> tuple[Path, ...]:
        """Discover raw files strictly below the selected USD-M directory."""
        directory = self.raw_directory(data_type)
        if not directory.exists():
            return ()
        files = (path for path in directory.rglob("*") if path.is_file())
        if suffix is not None:
            files = (path for path in files if path.suffix == suffix)
        return tuple(sorted(files))
