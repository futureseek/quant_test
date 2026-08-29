from datetime import UTC, datetime, timedelta
from decimal import Decimal

import polars as pl

from quant.data.aggregation import (
    IncrementalKlineAggregator,
    aggregate_kline_frame,
    compare_kline_frames,
    publish_aggregated_partition,
)


def _frame(count: int = 5) -> pl.DataFrame:
    rows = []
    start = datetime(2026, 7, 1, tzinfo=UTC)
    for i in range(count):
        t = start + timedelta(minutes=i)
        rows.append(
            {
                "exchange": "binance",
                "market_type": "perpetual",
                "symbol": "BTCUSDT",
                "interval": "1m",
                "open_time": t,
                "close_time": t + timedelta(minutes=1),
                "open": Decimal(i + 1),
                "high": Decimal(i + 2),
                "low": Decimal(i + 1),
                "close": Decimal(i + 1),
                "volume": Decimal("1.5"),
                "quote_volume": Decimal("2.5"),
                "trade_count": 1,
                "taker_buy_base_volume": Decimal("1"),
                "taker_buy_quote_volume": Decimal("2"),
            }
        )
    return pl.DataFrame(
        rows,
        schema={
            "exchange": pl.String,
            "market_type": pl.String,
            "symbol": pl.String,
            "interval": pl.String,
            "open_time": pl.Datetime("us", "UTC"),
            "close_time": pl.Datetime("us", "UTC"),
            "open": pl.Decimal(38, 18),
            "high": pl.Decimal(38, 18),
            "low": pl.Decimal(38, 18),
            "close": pl.Decimal(38, 18),
            "volume": pl.Decimal(38, 18),
            "quote_volume": pl.Decimal(38, 18),
            "trade_count": pl.Int64,
            "taker_buy_base_volume": pl.Decimal(38, 18),
            "taker_buy_quote_volume": pl.Decimal(38, 18),
        },
    )


def test_aggregate_uses_utc_ohlcv_and_sums():
    out = aggregate_kline_frame(_frame(), interval="5m")
    assert out.height == 1
    assert out["open"][0] == Decimal(1)
    assert out["high"][0] == Decimal(6)
    assert out["volume"][0] == Decimal("7.5")
    assert out["trade_count"][0] == 5


def test_missing_minute_does_not_publish_incomplete_bar():
    source = pl.concat([_frame().head(2), _frame().tail(2)])
    assert aggregate_kline_frame(source, interval="5m").height == 0


def test_incremental_and_batch_aggregation_match():
    source = _frame()
    incremental = IncrementalKlineAggregator("5m", is_trade=True)
    emitted = [incremental.add(row) for row in source.to_dicts()]
    emitted.append(incremental.flush())
    actual = [row for row in emitted if row is not None]
    assert actual == aggregate_kline_frame(source, interval="5m").to_dicts()


def test_native_comparison_reports_fields_and_missing_rows():
    local = aggregate_kline_frame(_frame(), interval="5m")
    changed = local.with_columns(pl.lit(Decimal("99"), dtype=pl.Decimal(38, 18)).alias("close"))
    differences = compare_kline_frames(local, changed)
    assert differences.select("field").to_series().to_list() == ["close"]
    missing = compare_kline_frames(local, changed.clear())
    assert missing.select("field").to_series().to_list() == ["__row__"]


def test_derived_partition_publication_is_atomic_and_idempotent(tmp_path):
    source_path = tmp_path / "source.parquet"
    source = _frame()
    source.write_parquet(source_path)
    aggregate = aggregate_kline_frame(source, interval="5m")
    destination = tmp_path / "derived" / "01"
    first = publish_aggregated_partition(
        destination=destination,
        frame=aggregate,
        source_path=source_path,
        source_dataset_id="sha256:" + "a" * 64,
    )
    second = publish_aggregated_partition(
        destination=destination,
        frame=aggregate,
        source_path=source_path,
        source_dataset_id="sha256:" + "a" * 64,
    )
    assert not first.reused
    assert second.reused
    assert first.metadata_path.is_file()
