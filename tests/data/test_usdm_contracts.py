from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import polars as pl
import pytest

from quant.data.contracts import (
    CONTRACT_VERSIONS,
    DECIMAL_38_18,
    FUNDING_RATE_CONTRACT,
    INSTRUMENT_CONTRACT,
    MARK_PRICE_KLINE_CONTRACT,
    METADATA_CONTRACTS,
    OPEN_INTEREST_CONTRACT,
    SCHEMA_VERSION,
    STANDARD_CONTRACTS,
    TRADE_KLINE_CONTRACT,
    StandardDataContract,
    dataframe_from_rows,
    validate_standard_frame,
)

OPEN_TIME = datetime(2026, 7, 1, tzinfo=UTC)
CLOSE_TIME = OPEN_TIME + timedelta(minutes=1)


def trade_kline_row() -> dict[str, object]:
    return {
        "exchange": "binance",
        "market_type": "perpetual",
        "symbol": "BTCUSDT",
        "interval": "1m",
        "open_time": OPEN_TIME,
        "close_time": CLOSE_TIME,
        "open": Decimal("60000.123456789012345678"),
        "high": Decimal("60001.123456789012345678"),
        "low": Decimal("59999.123456789012345678"),
        "close": Decimal("60000.223456789012345678"),
        "volume": Decimal("1.000000000000000001"),
        "quote_volume": Decimal("60000.123456789012345678"),
        "trade_count": 42,
        "taker_buy_base_volume": Decimal("0.500000000000000001"),
        "taker_buy_quote_volume": Decimal("30000.123456789012345678"),
    }


def mark_price_kline_row() -> dict[str, object]:
    row = trade_kline_row()
    return {column: row[column] for column in MARK_PRICE_KLINE_CONTRACT.schema}


def funding_rate_row() -> dict[str, object]:
    return {
        "exchange": "binance",
        "market_type": "perpetual",
        "symbol": "BTCUSDT",
        "funding_time": OPEN_TIME,
        "funding_rate": Decimal("-0.000012345678901234"),
        "mark_price": Decimal("60000.123456789012345678"),
        "rate_type": "realized",
    }


def instrument_row() -> dict[str, object]:
    return {
        "observed_at": OPEN_TIME,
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


def open_interest_row() -> dict[str, object]:
    return {
        "exchange": "binance",
        "market_type": "perpetual",
        "symbol": "BTCUSDT",
        "period": "5m",
        "timestamp": OPEN_TIME,
        "open_interest_quantity": Decimal("12345.678901234567890123"),
        "open_interest_value": Decimal("740740733.407407340740666666"),
    }


CONTRACT_CASES: tuple[tuple[StandardDataContract, dict[str, object]], ...] = (
    (TRADE_KLINE_CONTRACT, trade_kline_row()),
    (MARK_PRICE_KLINE_CONTRACT, mark_price_kline_row()),
    (FUNDING_RATE_CONTRACT, funding_rate_row()),
    (INSTRUMENT_CONTRACT, instrument_row()),
    (OPEN_INTEREST_CONTRACT, open_interest_row()),
)


@pytest.mark.parametrize(("contract", "row"), CONTRACT_CASES)
def test_each_standard_contract_accepts_a_minimal_legal_fixture(
    contract: StandardDataContract, row: dict[str, object]
) -> None:
    frame = dataframe_from_rows([row], contract)
    assert frame.schema == contract.schema
    assert frame.height == 1


@pytest.mark.parametrize(("contract", "row"), CONTRACT_CASES)
def test_each_standard_contract_rejects_an_illegal_market_fixture(
    contract: StandardDataContract, row: dict[str, object]
) -> None:
    invalid_row = {**row, "market_type": "spot"}
    with pytest.raises(ValueError, match="market_type 包含非法值"):
        dataframe_from_rows([invalid_row], contract)


@pytest.mark.parametrize(("contract", "row"), CONTRACT_CASES)
def test_decimal_parquet_round_trip_is_exact(
    tmp_path, contract: StandardDataContract, row: dict[str, object]
) -> None:
    frame = dataframe_from_rows([row], contract)
    path = tmp_path / f"{contract.data_type}.parquet"
    frame.write_parquet(path)

    restored = pl.read_parquet(path)

    validate_standard_frame(restored, contract)
    for column, dtype in contract.schema.items():
        if dtype == DECIMAL_38_18:
            assert restored.item(0, column) == row[column]


def test_contract_rejects_naive_datetime() -> None:
    frame = dataframe_from_rows([trade_kline_row()], TRADE_KLINE_CONTRACT).with_columns(
        pl.col("open_time").dt.replace_time_zone(None)
    )
    with pytest.raises(ValueError, match="schema 不匹配"):
        validate_standard_frame(frame, TRADE_KLINE_CONTRACT)


def test_contract_rejects_duplicate_unique_key() -> None:
    frame = dataframe_from_rows([trade_kline_row()], TRADE_KLINE_CONTRACT)
    duplicated = pl.concat([frame, frame])
    with pytest.raises(ValueError, match="重复唯一键"):
        validate_standard_frame(duplicated, TRADE_KLINE_CONTRACT)


def test_contract_rejects_wrong_decimal_precision() -> None:
    frame = dataframe_from_rows([trade_kline_row()], TRADE_KLINE_CONTRACT).with_columns(
        pl.col("open").cast(pl.Decimal(precision=38, scale=6))
    )
    with pytest.raises(ValueError, match="schema 不匹配"):
        validate_standard_frame(frame, TRADE_KLINE_CONTRACT)


def test_contract_rejects_lowercase_symbol_and_unknown_interval() -> None:
    invalid_symbol = {**trade_kline_row(), "symbol": "btcusdt"}
    with pytest.raises(ValueError, match="大写 Binance 标的"):
        dataframe_from_rows([invalid_symbol], TRADE_KLINE_CONTRACT)

    invalid_interval = {**trade_kline_row(), "interval": "2m"}
    with pytest.raises(ValueError, match="interval 包含非法值"):
        dataframe_from_rows([invalid_interval], TRADE_KLINE_CONTRACT)


def test_contract_rejects_incomplete_kline_boundary_and_negative_trade_count() -> None:
    incomplete = {**trade_kline_row(), "close_time": OPEN_TIME + timedelta(seconds=59)}
    with pytest.raises(ValueError, match="左闭右开边界"):
        dataframe_from_rows([incomplete], TRADE_KLINE_CONTRACT)

    negative_count = {**trade_kline_row(), "trade_count": -1}
    with pytest.raises(ValueError, match="trade_count 不能小于 0"):
        dataframe_from_rows([negative_count], TRADE_KLINE_CONTRACT)


def test_mark_price_schema_does_not_fake_volume() -> None:
    assert "volume" not in MARK_PRICE_KLINE_CONTRACT.schema
    assert "trade_count" not in MARK_PRICE_KLINE_CONTRACT.schema


def test_all_metadata_envelopes_start_with_explicit_versions() -> None:
    assert CONTRACT_VERSIONS.schema_version == SCHEMA_VERSION == 1
    assert CONTRACT_VERSIONS.quality_report_version == 1
    assert CONTRACT_VERSIONS.dataset_manifest_version == 1
    assert CONTRACT_VERSIONS.universe_manifest_version == 1
    assert all(contract.schema_version == 1 for contract in STANDARD_CONTRACTS.values())
    assert set(METADATA_CONTRACTS) == {
        "quality_report",
        "dataset_manifest",
        "universe_manifest",
    }
    assert all(
        contract.version_field == "schema_version" for contract in METADATA_CONTRACTS.values()
    )
    assert all(contract.version == 1 for contract in METADATA_CONTRACTS.values())
