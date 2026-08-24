from __future__ import annotations

import hashlib
import io
import json
import zipfile
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path

import polars as pl
import pytest

from quant.data.contracts import (
    DECIMAL_38_18,
    FUNDING_RATE_CONTRACT,
    INSTRUMENT_CONTRACT,
    MARK_PRICE_KLINE_CONTRACT,
    OPEN_INTEREST_CONTRACT,
    TRADE_KLINE_CONTRACT,
    StandardDataType,
    validate_standard_frame,
)
from quant.data.standardization import (
    normalize_funding_rate_history,
    normalize_instrument_snapshot,
    normalize_kline_archive,
    normalize_open_interest_history,
    standardize_usdm_month,
)
from quant.data.usdm_sources import FUNDING_RATE_COLUMNS, KLINE_COLUMNS

OPEN_MS = 1782864000000
OPEN_US = 1782864000000000


def archive(filename: str, columns: tuple[str, ...], rows: list[tuple[str, ...]]) -> bytes:
    buffer = io.BytesIO()
    text = ",".join(columns) + "\n"
    text += "".join(",".join(row) + "\n" for row in rows)
    with zipfile.ZipFile(buffer, "w") as output:
        output.writestr(filename, text)
    return buffer.getvalue()


def kline_row(open_timestamp: int, *, microseconds: bool = False) -> tuple[str, ...]:
    close_offset = 60_000_000 - 1 if microseconds else 60_000 - 1
    return (
        str(open_timestamp),
        "0.000000010000000001",
        "0.000000030000000003",
        "0.000000009000000001",
        "0.000000020000000002",
        "12345678901234567890.123456789012345678",
        str(open_timestamp + close_offset),
        "1.234567890123456789",
        "42",
        "0.123456789012345678",
        "0.987654321098765432",
        "0",
    )


@pytest.mark.parametrize(("timestamp", "microseconds"), [(OPEN_MS, False), (OPEN_US, True)])
def test_kline_strings_normalize_to_exact_decimal_utc_parquet(
    tmp_path: Path, timestamp: int, microseconds: bool
) -> None:
    contents = archive(
        "BTCUSDT-1m.csv", KLINE_COLUMNS, [kline_row(timestamp, microseconds=microseconds)]
    )
    frame = normalize_kline_archive(
        contents,
        symbol="btcusdt",
        interval="1m",
        data_type=StandardDataType.TRADE_KLINES,
    )
    output = tmp_path / "trade.parquet"
    frame.write_parquet(output)
    restored = pl.read_parquet(output)

    validate_standard_frame(restored, TRADE_KLINE_CONTRACT)
    assert restored.schema == TRADE_KLINE_CONTRACT.schema
    assert restored.item(0, "open") == Decimal("0.000000010000000001")
    assert restored.item(0, "volume") == Decimal("12345678901234567890.123456789012345678")
    assert restored.item(0, "open_time") == datetime(2026, 7, 1, tzinfo=UTC)
    assert restored.item(0, "close_time") == datetime(2026, 7, 1, 0, 1, tzinfo=UTC)
    assert all(
        dtype == DECIMAL_38_18
        for name, dtype in restored.schema.items()
        if name
        in {
            "open",
            "high",
            "low",
            "close",
            "volume",
            "quote_volume",
            "taker_buy_base_volume",
            "taker_buy_quote_volume",
        }
    )


def test_mark_price_drops_fake_volume_and_rejects_lossy_decimal() -> None:
    contents = archive("mark.csv", KLINE_COLUMNS, [kline_row(OPEN_MS)])
    frame = normalize_kline_archive(
        contents,
        symbol="BTCUSDT",
        interval="1m",
        data_type=StandardDataType.MARK_PRICE_KLINES,
    )
    assert frame.schema == MARK_PRICE_KLINE_CONTRACT.schema
    assert "volume" not in frame.columns

    lossy = list(kline_row(OPEN_MS))
    lossy[1] = "0.0000000000000000001"
    with pytest.raises(ValueError, match=r"Decimal\(38,18\)"):
        normalize_kline_archive(
            archive("bad.csv", KLINE_COLUMNS, [tuple(lossy)]),
            symbol="BTCUSDT",
            interval="1m",
            data_type=StandardDataType.TRADE_KLINES,
        )


def test_funding_archive_and_rest_are_cross_checked_with_exact_negative_rate() -> None:
    funding_archive = archive(
        "funding.csv",
        FUNDING_RATE_COLUMNS,
        [(str(OPEN_MS), "8", "-0.000012345678901234")],
    )
    rest = [
        {
            "symbol": "BTCUSDT",
            "fundingRate": "-0.000012345678901234",
            "fundingTime": OPEN_MS,
            "markPrice": "0.000000010000000001",
            "rateType": "Regular",
        }
    ]
    frame = normalize_funding_rate_history(funding_archive, rest, symbol="BTCUSDT")

    assert frame.schema == FUNDING_RATE_CONTRACT.schema
    assert frame.item(0, "funding_rate") == Decimal("-0.000012345678901234")
    assert frame.item(0, "mark_price") == Decimal("0.000000010000000001")
    assert frame.item(0, "rate_type") == "regular"

    rest[0]["fundingRate"] = "0.1"
    with pytest.raises(ValueError, match="归档与 REST 不一致"):
        normalize_funding_rate_history(funding_archive, rest, symbol="BTCUSDT")


def test_exchange_info_and_open_interest_match_frozen_contracts() -> None:
    instrument = normalize_instrument_snapshot(
        exchange_info_payload(),
        symbol="BTCUSDT",
        observed_at=datetime(2026, 8, 22, 12, tzinfo=UTC),
        raw_snapshot_sha256="a" * 64,
    )
    oi = normalize_open_interest_history(
        [
            {
                "symbol": "BTCUSDT",
                "sumOpenInterest": "12345.678901234567890123",
                "sumOpenInterestValue": "740740733.407407340740666666",
                "timestamp": OPEN_US,
            }
        ],
        symbol="BTCUSDT",
    )

    assert instrument.schema == INSTRUMENT_CONTRACT.schema
    assert instrument.item(0, "price_tick") == Decimal("0.100000000000000000")
    assert instrument.item(0, "min_notional") == Decimal("5.000000000000000000")
    assert oi.schema == OPEN_INTEREST_CONTRACT.schema
    assert oi.item(0, "open_interest_quantity") == Decimal("12345.678901234567890123")


def test_month_job_partitions_by_utc_date_is_idempotent_and_preserves_raw(
    tmp_path: Path,
) -> None:
    data_root = tmp_path / "data"
    raw_hashes = create_raw_month(data_root)

    first = standardize_usdm_month(
        data_root=data_root,
        instrument_observation_date=date(2026, 8, 22),
    )
    second = standardize_usdm_month(
        data_root=data_root,
        instrument_observation_date=date(2026, 8, 22),
    )

    assert first.row_counts == {
        StandardDataType.TRADE_KLINES: 2,
        StandardDataType.MARK_PRICE_KLINES: 2,
        StandardDataType.FUNDING_RATES: 1,
        StandardDataType.INSTRUMENTS: 1,
    }
    assert len(first.partitions) == 6
    assert all(not item.reused for item in first.partitions)
    assert all(item.reused for item in second.partitions)
    trade_days = [
        item for item in first.partitions if item.data_type is StandardDataType.TRADE_KLINES
    ]
    assert [item.row_count for item in trade_days] == [1, 1]
    assert trade_days[0].path.parts[-6:] == (
        "klines_1m",
        "BTCUSDT",
        "2026",
        "07",
        "01",
        "data.parquet",
    )
    for item in first.partitions:
        contract = {
            StandardDataType.TRADE_KLINES: TRADE_KLINE_CONTRACT,
            StandardDataType.MARK_PRICE_KLINES: MARK_PRICE_KLINE_CONTRACT,
            StandardDataType.FUNDING_RATES: FUNDING_RATE_CONTRACT,
            StandardDataType.INSTRUMENTS: INSTRUMENT_CONTRACT,
        }[item.data_type]
        restored = pl.read_parquet(item.path)
        assert restored.schema == contract.schema
        assert restored.height == item.row_count
        validate_standard_frame(restored, contract)
        metadata = json.loads((item.path.parent / "normalization.json").read_text("utf-8"))
        assert metadata["row_count"] == item.row_count
        assert metadata["min_event_time"] == item.min_event_time.isoformat()
        assert metadata["max_event_time"] == item.max_event_time.isoformat()
    assert current_raw_hashes(data_root) == raw_hashes


def test_month_job_rejects_incomplete_existing_processed_partition(tmp_path: Path) -> None:
    data_root = tmp_path / "data"
    create_raw_month(data_root)
    incomplete = data_root / "processed/binance/usdm/klines_1m/BTCUSDT/2026/07/01"
    incomplete.mkdir(parents=True)
    (incomplete / "unexpected.txt").write_text("user data", encoding="utf-8")

    with pytest.raises(ValueError, match="已存在但不完整"):
        standardize_usdm_month(
            data_root=data_root,
            instrument_observation_date=date(2026, 8, 22),
        )
    assert (incomplete / "unexpected.txt").read_text("utf-8") == "user data"


def create_raw_month(data_root: Path) -> dict[str, str]:
    next_day = OPEN_MS + 86_400_000
    trade = archive(
        "BTCUSDT-1m-2026-07.csv",
        KLINE_COLUMNS,
        [kline_row(OPEN_MS), kline_row(next_day)],
    )
    mark = archive(
        "BTCUSDT-1m-2026-07.csv",
        KLINE_COLUMNS,
        [kline_row(OPEN_MS), kline_row(next_day)],
    )
    funding = archive(
        "BTCUSDT-fundingRate-2026-07.csv",
        FUNDING_RATE_COLUMNS,
        [(str(OPEN_MS), "8", "-0.000012345678901234")],
    )
    rest = json.dumps(
        [
            {
                "symbol": "BTCUSDT",
                "fundingRate": "-0.000012345678901234",
                "fundingTime": OPEN_MS,
                "markPrice": "60000.123456789012345678",
                "rateType": "Regular",
            }
        ]
    ).encode()
    exchange_info = json.dumps(exchange_info_payload()).encode()
    write_source(
        data_root / "raw/binance/usdm/klines/BTCUSDT/1m/2026/07",
        "BTCUSDT-1m-2026-07.zip",
        trade,
    )
    write_source(
        data_root / "raw/binance/usdm/mark_price_klines/BTCUSDT/1m/2026/07",
        "BTCUSDT-1m-2026-07.zip",
        mark,
    )
    write_source(
        data_root / "raw/binance/usdm/funding_rates/BTCUSDT/2026/07",
        "BTCUSDT-fundingRate-2026-07.zip",
        funding,
    )
    write_source(
        data_root / "raw/binance/usdm/funding_rates/BTCUSDT/2026/07/rest",
        "fundingRateHistory.json",
        rest,
    )
    write_source(
        data_root / "raw/binance/usdm/exchange_info/2026/08/22",
        "exchangeInfo.json",
        exchange_info,
    )
    return current_raw_hashes(data_root)


def write_source(directory: Path, filename: str, contents: bytes) -> None:
    directory.mkdir(parents=True)
    sha256 = hashlib.sha256(contents).hexdigest()
    (directory / filename).write_bytes(contents)
    (directory / "metadata.json").write_text(
        json.dumps(
            {
                "sha256": sha256,
                "downloaded_at": "2026-08-22T12:00:00+00:00",
            }
        ),
        encoding="utf-8",
    )


def current_raw_hashes(data_root: Path) -> dict[str, str]:
    return {
        path.relative_to(data_root).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
        for path in (data_root / "raw").rglob("*")
        if path.is_file()
    }


def exchange_info_payload() -> dict[str, object]:
    return {
        "serverTime": 1,
        "symbols": [
            {
                "symbol": "BTCUSDT",
                "status": "TRADING",
                "contractType": "PERPETUAL",
                "onboardDate": 1567900800000,
                "baseAsset": "BTC",
                "quoteAsset": "USDT",
                "marginAsset": "USDT",
                "orderTypes": ["MARKET", "LIMIT"],
                "filters": [
                    {"filterType": "PRICE_FILTER", "tickSize": "0.100000000000000000"},
                    {
                        "filterType": "LOT_SIZE",
                        "stepSize": "0.001000000000000000",
                        "minQty": "0.001000000000000000",
                    },
                    {"filterType": "MIN_NOTIONAL", "notional": "5.000000000000000000"},
                ],
            }
        ],
    }
