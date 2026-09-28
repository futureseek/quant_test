from pathlib import Path

import pytest

from quant.data.contracts import StandardDataType
from quant.data.paths import UsdmDataPaths


def test_usdm_layout_creates_three_isolated_layers(tmp_path: Path) -> None:
    paths = UsdmDataPaths(tmp_path / "data")

    created = paths.initialize()

    assert len(created) == 21
    assert all(path.is_dir() for path in created)
    assert paths.raw_root == tmp_path / "data" / "raw" / "binance" / "usdm"
    assert paths.processed_root == tmp_path / "data" / "processed" / "binance" / "usdm"
    assert paths.metadata_root == tmp_path / "data" / "metadata"
    assert (paths.processed_root / "klines_5m") in created
    assert (paths.processed_root / "klines_15m") in created
    assert (paths.processed_root / "klines_1h") in created
    assert (paths.processed_root / "mark_price_klines_5m") in created
    assert (paths.processed_root / "mark_price_klines_15m") in created
    assert (paths.processed_root / "mark_price_klines_1h") in created
    assert paths.raw_universe_observations_root in created
    assert paths.processed_universe_observations_root in created


def test_usdm_discovery_never_scans_legacy_spot_directory(tmp_path: Path) -> None:
    paths = UsdmDataPaths(tmp_path / "data")
    legacy = paths.data_root / "raw" / "BTCUSDT" / "m5" / "2026" / "07"
    legacy.mkdir(parents=True)
    (legacy / "klines.parquet").write_bytes(b"legacy")
    usdm = paths.raw_directory(StandardDataType.TRADE_KLINES) / "BTCUSDT" / "1m"
    usdm.mkdir(parents=True)
    expected = usdm / "2026-07.zip"
    expected.write_bytes(b"usdm")

    discovered = paths.discover_raw_files(StandardDataType.TRADE_KLINES)

    assert discovered == (expected,)
    assert all("raw\\BTCUSDT" not in str(path) for path in discovered)


def test_usdm_discovery_can_filter_suffix(tmp_path: Path) -> None:
    paths = UsdmDataPaths(tmp_path / "data")
    raw = paths.raw_directory(StandardDataType.FUNDING_RATES)
    raw.mkdir(parents=True)
    (raw / "rates.json").write_text("{}", encoding="utf-8")
    expected = raw / "rates.parquet"
    expected.write_bytes(b"fixture")

    assert paths.discover_raw_files(StandardDataType.FUNDING_RATES, suffix=".parquet") == (
        expected,
    )


def test_metadata_directory_rejects_arbitrary_paths(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="未知 metadata 目录"):
        UsdmDataPaths(tmp_path / "data").metadata_directory("../legacy")
