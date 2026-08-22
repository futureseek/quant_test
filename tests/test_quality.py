import polars as pl

from quant.data import validate_ohlcv


def test_validate_ohlcv_reports_valid_data() -> None:
    frame = pl.DataFrame(
        {
            "open_time": [1, 2],
            "open": [100.0, 101.0],
            "high": [102.0, 103.0],
            "low": [99.0, 100.0],
            "close": [101.0, 102.0],
            "volume": [1.0, 2.0],
        }
    )
    report = validate_ohlcv(frame)
    assert report.is_valid
    assert report.row_count == 2
    assert report.schema_version == 1


def test_validate_ohlcv_detects_duplicate_timestamp() -> None:
    frame = pl.DataFrame(
        {
            "open_time": [1, 1],
            "open": [100.0, 101.0],
            "high": [102.0, 103.0],
            "low": [99.0, 100.0],
            "close": [101.0, 102.0],
            "volume": [1.0, 2.0],
        }
    )
    report = validate_ohlcv(frame)
    assert not report.is_valid
    assert report.duplicate_timestamps == 1
