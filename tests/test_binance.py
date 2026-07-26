import hashlib

from quant.data.binance import (
    build_daily_url,
    build_monthly_url,
    daily_output_paths,
    expected_sha256,
    output_paths,
    parse_klines_csv,
    verify_sha256,
)


def test_build_monthly_url() -> None:
    assert build_monthly_url("btcusdt", "5m", "2026-06") == (
        "https://data.binance.vision/data/spot/monthly/klines/"
        "BTCUSDT/5m/BTCUSDT-5m-2026-06.zip"
    )


def test_build_daily_url() -> None:
    assert build_daily_url("BTCUSDT", "5m", "2026-07-25") == (
        "https://data.binance.vision/data/spot/daily/klines/"
        "BTCUSDT/5m/BTCUSDT-5m-2026-07-25.zip"
    )


def test_parse_klines_csv_converts_microsecond_timestamps_to_utc() -> None:
    contents = (
        b"1780272000000000,100,102,99,101,2,1780272299999999,201,4,1,100,0\n"
    )
    frame = parse_klines_csv(contents, "BTCUSDT", "5m")
    assert frame.columns[:3] == ["symbol", "interval", "open_time"]
    assert str(frame.schema["open_time"]) == "Datetime(time_unit='us', time_zone='UTC')"
    assert frame.item(0, "close") == 101.0


def test_checksum_validation() -> None:
    contents = b"market-data"
    digest = hashlib.sha256(contents).hexdigest()
    assert expected_sha256(f"{digest}  file.zip\n".encode()) == digest
    assert verify_sha256(contents, digest) == digest


def test_output_paths_use_compact_partitions(tmp_path) -> None:
    parquet_path, metadata_path = output_paths(tmp_path, "BTCUSDT", "5m", "2026-06")
    assert parquet_path == tmp_path / "BTCUSDT" / "m5" / "2026" / "06" / "klines.parquet"
    assert metadata_path.parent == parquet_path.parent


def test_daily_output_paths_include_day_partition(tmp_path) -> None:
    parquet_path, _ = daily_output_paths(tmp_path, "BTCUSDT", "5m", "2026-07-25")
    assert parquet_path == tmp_path / "BTCUSDT" / "m5" / "2026" / "07" / "25" / "klines.parquet"
