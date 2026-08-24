from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import polars as pl
import pytest

from quant.data.contracts import (
    FUNDING_RATE_CONTRACT,
    INSTRUMENT_CONTRACT,
    MARK_PRICE_KLINE_CONTRACT,
    TRADE_KLINE_CONTRACT,
    dataframe_from_rows,
)
from quant.data.usdm_quality import FAILED, PASSED, validate_usdm_month

START = datetime(2026, 7, 1, tzinfo=UTC)


@pytest.fixture
def short_month(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "quant.data.usdm_quality._month_bounds",
        lambda _month: (START, START + timedelta(minutes=3)),
    )


def test_valid_month_passes_with_visible_warning_and_idempotent_report(
    tmp_path: Path, short_month: None
) -> None:
    data_root = create_valid_processed_data(tmp_path)

    first = validate_usdm_month(data_root=data_root)
    second = validate_usdm_month(data_root=data_root)

    assert first.report.status == PASSED
    assert first.report.blocking_issue_count == 0
    assert first.report.warning_count == 1
    assert first.report.partition_count == 4
    assert first.report.row_counts["trade_klines"] == 3
    assert first.path == second.path
    assert not first.reused
    assert second.reused
    assert json.loads(first.path.read_text("utf-8"))["status"] == PASSED
    assert rule(first, "instrument_historical_approximation").passed is False


def test_deleted_bar_blocks_continuity_and_cross_source_coverage(
    tmp_path: Path, short_month: None
) -> None:
    data_root = create_valid_processed_data(tmp_path)
    trade_path = partition_path(data_root, "klines_1m", "2026/07/01")
    frame = pl.read_parquet(trade_path).slice(0, 2)
    write_partition(trade_path, frame)

    result = validate_usdm_month(data_root=data_root)

    assert result.report.status == FAILED
    assert not rule(result, "kline_continuity").passed
    assert "缺失 1" in rule(result, "kline_continuity").issues[0].message
    assert not rule(result, "trade_mark_coverage").passed
    assert not (data_root / "metadata/datasets").exists()


def test_duplicate_and_disordered_bar_are_both_reported(tmp_path: Path, short_month: None) -> None:
    data_root = create_valid_processed_data(tmp_path)
    trade_path = partition_path(data_root, "klines_1m", "2026/07/01")
    original = pl.read_parquet(trade_path)
    changed = pl.concat([original.slice(1, 1), original.slice(0, 1), original.slice(1, 1)])
    write_partition(trade_path, changed)

    result = validate_usdm_month(data_root=data_root)
    identity = rule(result, "unique_keys_and_order")

    assert result.report.status == FAILED
    assert any("重复唯一键" in issue.message for issue in identity.issues)
    assert any("未按升序" in issue.message for issue in identity.issues)


def test_invalid_ohlc_and_negative_quantity_are_blocking(tmp_path: Path, short_month: None) -> None:
    data_root = create_valid_processed_data(tmp_path)
    trade_path = partition_path(data_root, "klines_1m", "2026/07/01")
    changed = pl.read_parquet(trade_path).with_columns(
        pl.when(pl.col("open_time") == START)
        .then(pl.lit(Decimal("99"), dtype=TRADE_KLINE_CONTRACT.schema["high"]))
        .otherwise(pl.col("high"))
        .alias("high"),
        pl.when(pl.col("open_time") == START)
        .then(pl.lit(Decimal("-1"), dtype=TRADE_KLINE_CONTRACT.schema["volume"]))
        .otherwise(pl.col("volume"))
        .alias("volume"),
    )
    write_partition(trade_path, changed)

    result = validate_usdm_month(data_root=data_root)
    values = rule(result, "ohlc_and_quantities")

    assert result.report.status == FAILED
    assert any("非法 OHLC" in issue.message for issue in values.issues)
    assert any("负数量" in issue.message for issue in values.issues)


def test_removed_funding_event_conflicts_with_normalization_summary(
    tmp_path: Path, short_month: None
) -> None:
    data_root = create_valid_processed_data(tmp_path)
    funding_path = partition_path(data_root, "funding_rates", "2026/07/01")
    write_partition(funding_path, pl.read_parquet(funding_path).slice(0, 1), update_metadata=False)

    result = validate_usdm_month(data_root=data_root)

    assert result.report.status == FAILED
    funding = rule(result, "funding_coverage")
    assert any("normalization.json 不一致" in issue.message for issue in funding.issues)


def test_schema_null_and_invalid_instrument_rules_are_blocking(
    tmp_path: Path, short_month: None
) -> None:
    data_root = create_valid_processed_data(tmp_path)
    mark_path = partition_path(data_root, "mark_price_klines_1m", "2026/07/01")
    changed_mark = pl.read_parquet(mark_path).with_columns(
        pl.when(pl.col("open_time") == START).then(None).otherwise(pl.col("close")).alias("close")
    )
    write_partition(mark_path, changed_mark)
    instrument_path = partition_path(data_root, "instruments", "2026/08/24")
    changed_instrument = pl.read_parquet(instrument_path).with_columns(
        pl.lit("BREAK").alias("status")
    )
    write_partition(instrument_path, changed_instrument)

    result = validate_usdm_month(data_root=data_root)

    assert result.report.status == FAILED
    assert any("空值" in issue.message for issue in rule(result, "schema_and_nulls").issues)
    assert not rule(result, "instrument_rules").passed


def rule(result, rule_id: str):
    return next(item for item in result.report.rules if item.rule_id == rule_id)


def create_valid_processed_data(tmp_path: Path) -> Path:
    data_root = tmp_path / "data"
    funding_raw = data_root / "raw/binance/usdm/funding_rates/BTCUSDT/2026/07"
    funding_raw.mkdir(parents=True)
    (funding_raw / "metadata.json").write_text(
        json.dumps({"inspection": {"row_count": 2}}), encoding="utf-8"
    )
    trade_rows = [trade_row(START + timedelta(minutes=index)) for index in range(3)]
    trade = dataframe_from_rows(trade_rows, TRADE_KLINE_CONTRACT)
    mark = dataframe_from_rows(
        [
            {column: row[column] for column in MARK_PRICE_KLINE_CONTRACT.schema}
            for row in trade_rows
        ],
        MARK_PRICE_KLINE_CONTRACT,
    )
    funding = dataframe_from_rows(
        [funding_row(START), funding_row(START + timedelta(minutes=2))],
        FUNDING_RATE_CONTRACT,
    )
    instrument = dataframe_from_rows([instrument_row()], INSTRUMENT_CONTRACT)
    write_partition(partition_path(data_root, "klines_1m", "2026/07/01"), trade)
    write_partition(partition_path(data_root, "mark_price_klines_1m", "2026/07/01"), mark)
    write_partition(partition_path(data_root, "funding_rates", "2026/07/01"), funding)
    write_partition(partition_path(data_root, "instruments", "2026/08/24"), instrument)
    return data_root


def partition_path(data_root: Path, directory: str, day: str) -> Path:
    return data_root / "processed/binance/usdm" / directory / "BTCUSDT" / day / "data.parquet"


def write_partition(path: Path, frame: pl.DataFrame, *, update_metadata: bool = True) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    frame.write_parquet(path)
    metadata_path = path.parent / "normalization.json"
    if not update_metadata and metadata_path.exists():
        return
    event_column = next(
        column for column in ("open_time", "funding_time", "observed_at") if column in frame.columns
    )
    times = frame.get_column(event_column).to_list()
    metadata_path.write_text(
        json.dumps(
            {
                "row_count": frame.height,
                "min_event_time": min(times).isoformat(),
                "max_event_time": max(times).isoformat(),
            }
        ),
        encoding="utf-8",
    )


def trade_row(open_time: datetime) -> dict[str, object]:
    return {
        "exchange": "binance",
        "market_type": "perpetual",
        "symbol": "BTCUSDT",
        "interval": "1m",
        "open_time": open_time,
        "close_time": open_time + timedelta(minutes=1),
        "open": Decimal("100.000000000000000000"),
        "high": Decimal("102.000000000000000000"),
        "low": Decimal("99.000000000000000000"),
        "close": Decimal("101.000000000000000000"),
        "volume": Decimal("1.000000000000000000"),
        "quote_volume": Decimal("101.000000000000000000"),
        "trade_count": 2,
        "taker_buy_base_volume": Decimal("0.500000000000000000"),
        "taker_buy_quote_volume": Decimal("50.500000000000000000"),
    }


def funding_row(funding_time: datetime) -> dict[str, object]:
    return {
        "exchange": "binance",
        "market_type": "perpetual",
        "symbol": "BTCUSDT",
        "funding_time": funding_time,
        "funding_rate": Decimal("-0.000100000000000000"),
        "mark_price": Decimal("101.000000000000000000"),
        "rate_type": "regular",
    }


def instrument_row() -> dict[str, object]:
    observed_at = datetime(2026, 8, 24, tzinfo=UTC)
    return {
        "observed_at": observed_at,
        "exchange": "binance",
        "market_type": "perpetual",
        "symbol": "BTCUSDT",
        "status": "TRADING",
        "contract_type": "PERPETUAL",
        "onboard_date": datetime(2019, 9, 8, tzinfo=UTC),
        "base_asset": "BTC",
        "quote_asset": "USDT",
        "margin_asset": "USDT",
        "price_tick": Decimal("0.100000000000000000"),
        "quantity_step": Decimal("0.001000000000000000"),
        "min_quantity": Decimal("0.001000000000000000"),
        "min_notional": Decimal("5.000000000000000000"),
        "supported_order_types": ["MARKET", "LIMIT"],
        "raw_snapshot_sha256": "a" * 64,
    }
