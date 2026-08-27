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
from quant.data.dataset_manifest import (
    publish_usdm_dataset,
    resolve_dataset_alias,
    verify_dataset,
)

START = datetime(2026, 7, 1, tzinfo=UTC)


@pytest.fixture
def dataset_root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setattr(
        "quant.data.usdm_quality._month_bounds",
        lambda _month: (START, START + timedelta(minutes=1)),
    )
    data_root = tmp_path / "data"
    raw = data_root / "raw/binance/usdm/funding_rates/BTCUSDT/2026/07"
    raw.mkdir(parents=True)
    (raw / "metadata.json").write_text(
        json.dumps({"inspection": {"row_count": 1}}), encoding="utf-8"
    )
    write_partition(
        data_root / "processed/binance/usdm/klines_1m/BTCUSDT/2026/07/01/data.parquet",
        dataframe_from_rows([trade_row()], TRADE_KLINE_CONTRACT),
    )
    write_partition(
        data_root / "processed/binance/usdm/mark_price_klines_1m/BTCUSDT/2026/07/01/data.parquet",
        dataframe_from_rows([mark_row()], MARK_PRICE_KLINE_CONTRACT),
    )
    write_partition(
        data_root / "processed/binance/usdm/funding_rates/BTCUSDT/2026/07/01/data.parquet",
        dataframe_from_rows([funding_row()], FUNDING_RATE_CONTRACT),
    )
    write_partition(
        data_root / "processed/binance/usdm/instruments/BTCUSDT/2026/08/24/data.parquet",
        dataframe_from_rows([instrument_row()], INSTRUMENT_CONTRACT),
    )
    return data_root


def test_same_content_reuses_dataset_and_independent_verification(
    dataset_root: Path,
) -> None:
    first = publish(dataset_root, alias="btc_july", created_at=datetime(2026, 8, 27, tzinfo=UTC))
    second = publish(
        dataset_root,
        alias="btc_july",
        created_at=datetime(2030, 1, 1, tzinfo=UTC),
    )
    verified = verify_dataset(data_root=dataset_root, dataset_id=first.manifest.dataset_id)

    assert first.manifest.dataset_id == second.manifest.dataset_id
    assert not first.reused
    assert second.reused
    assert first.manifest_path == second.manifest_path
    assert verified.partition_count == 4
    assert verified.row_count == 4
    assert verified.warning_count == 1
    assert resolve_dataset_alias(data_root=dataset_root, alias="btc_july") == (
        first.manifest.dataset_id
    )


def test_alias_and_created_at_do_not_change_content_identity(dataset_root: Path) -> None:
    first = publish(dataset_root, alias="first_alias")
    second = publish(
        dataset_root,
        alias="second_alias",
        created_at=datetime(2035, 1, 1, tzinfo=UTC),
    )

    assert first.manifest.dataset_id == second.manifest.dataset_id
    assert resolve_dataset_alias(data_root=dataset_root, alias="first_alias") == (
        first.manifest.dataset_id
    )
    assert resolve_dataset_alias(data_root=dataset_root, alias="second_alias") == (
        first.manifest.dataset_id
    )


def test_partition_value_and_universe_change_dataset_id(dataset_root: Path) -> None:
    first = publish(dataset_root, alias="original")
    trade_path = dataset_root / "processed/binance/usdm/klines_1m/BTCUSDT/2026/07/01/data.parquet"
    changed = pl.read_parquet(trade_path).with_columns(
        pl.lit(Decimal("100.500000000000000000"), dtype=TRADE_KLINE_CONTRACT.schema["close"]).alias(
            "close"
        )
    )
    changed.write_parquet(trade_path)
    second = publish(dataset_root, alias="changed")
    third = publish(
        dataset_root,
        alias="other_universe",
        universe_id="another_universe_v1",
    )

    assert (
        len({first.manifest.dataset_id, second.manifest.dataset_id, third.manifest.dataset_id}) == 3
    )
    with pytest.raises(ValueError, match="分区 SHA-256 不一致"):
        verify_dataset(data_root=dataset_root, dataset_id=first.manifest.dataset_id)


def test_failed_quality_cannot_publish_verified_dataset(dataset_root: Path) -> None:
    trade_path = dataset_root / "processed/binance/usdm/klines_1m/BTCUSDT/2026/07/01/data.parquet"
    invalid = pl.read_parquet(trade_path).with_columns(
        pl.lit(Decimal("90.000000000000000000"), dtype=TRADE_KLINE_CONTRACT.schema["high"]).alias(
            "high"
        )
    )
    invalid.write_parquet(trade_path)

    with pytest.raises(ValueError, match="质量报告未通过"):
        publish(dataset_root, alias="must_fail")

    datasets_root = dataset_root / "metadata/datasets"
    assert not datasets_root.exists() or not dataset_directories(datasets_root)


def test_manifest_and_partition_tampering_are_detected(dataset_root: Path) -> None:
    result = publish(dataset_root, alias="tamper_test")
    payload = json.loads(result.manifest_path.read_text("utf-8"))
    payload["universe_id"] = "tampered"
    result.manifest_path.write_text(json.dumps(payload), encoding="utf-8")

    with pytest.raises(ValueError, match="dataset_id 不一致"):
        verify_dataset(data_root=dataset_root, dataset_id=result.manifest.dataset_id)


def test_interrupted_publish_leaves_old_dataset_and_alias_intact(
    dataset_root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    first = publish(dataset_root, alias="stable")
    trade_path = dataset_root / "processed/binance/usdm/klines_1m/BTCUSDT/2026/07/01/data.parquet"
    pl.read_parquet(trade_path).with_columns(
        pl.lit(Decimal("100.250000000000000000"), dtype=TRADE_KLINE_CONTRACT.schema["close"]).alias(
            "close"
        )
    ).write_parquet(trade_path)
    datasets_root = dataset_root / "metadata/datasets"
    before = dataset_directories(datasets_root)

    def interrupt(_staging: Path, _destination: Path) -> None:
        raise OSError("simulated publish interruption")

    monkeypatch.setattr("quant.data.dataset_manifest._atomic_promote_directory", interrupt)
    with pytest.raises(OSError, match="simulated"):
        publish(dataset_root, alias="new_alias")

    assert dataset_directories(datasets_root) == before
    assert not tuple(datasets_root.glob(".*.staging-*"))
    assert resolve_dataset_alias(data_root=dataset_root, alias="stable") == (
        first.manifest.dataset_id
    )
    with pytest.raises(ValueError, match="alias 无效"):
        resolve_dataset_alias(data_root=dataset_root, alias="new_alias")


def test_existing_alias_cannot_silently_change_target(dataset_root: Path) -> None:
    first = publish(dataset_root, alias="fixed_alias")
    trade_path = dataset_root / "processed/binance/usdm/klines_1m/BTCUSDT/2026/07/01/data.parquet"
    pl.read_parquet(trade_path).with_columns(
        pl.lit(Decimal("100.750000000000000000"), dtype=TRADE_KLINE_CONTRACT.schema["close"]).alias(
            "close"
        )
    ).write_parquet(trade_path)

    with pytest.raises(ValueError, match="已指向其他内容"):
        publish(dataset_root, alias="fixed_alias")
    assert resolve_dataset_alias(data_root=dataset_root, alias="fixed_alias") == (
        first.manifest.dataset_id
    )


def publish(
    data_root: Path,
    *,
    alias: str,
    universe_id: str = "btcusdt_single_v1",
    created_at: datetime | None = None,
):
    return publish_usdm_dataset(
        data_root=data_root,
        symbol="BTCUSDT",
        interval="1m",
        month="2026-07",
        universe_id=universe_id,
        alias=alias,
        created_at=created_at,
    )


def dataset_directories(datasets_root: Path) -> set[str]:
    return {
        path.name for path in datasets_root.iterdir() if path.is_dir() and path.name != "aliases"
    }


def write_partition(path: Path, frame: pl.DataFrame) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    frame.write_parquet(path)
    event_column = next(
        column for column in ("open_time", "funding_time", "observed_at") if column in frame.columns
    )
    times = frame.get_column(event_column).to_list()
    (path.parent / "normalization.json").write_text(
        json.dumps(
            {
                "row_count": frame.height,
                "min_event_time": min(times).isoformat(),
                "max_event_time": max(times).isoformat(),
                "sources": [
                    {
                        "path": "data/raw/fixture",
                        "sha256": "a" * 64,
                        "downloaded_at": "2026-08-24T00:00:00+00:00",
                    }
                ],
            }
        ),
        encoding="utf-8",
    )


def trade_row() -> dict[str, object]:
    return {
        "exchange": "binance",
        "market_type": "perpetual",
        "symbol": "BTCUSDT",
        "interval": "1m",
        "open_time": START,
        "close_time": START + timedelta(minutes=1),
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


def mark_row() -> dict[str, object]:
    row = trade_row()
    return {column: row[column] for column in MARK_PRICE_KLINE_CONTRACT.schema}


def funding_row() -> dict[str, object]:
    return {
        "exchange": "binance",
        "market_type": "perpetual",
        "symbol": "BTCUSDT",
        "funding_time": START,
        "funding_rate": Decimal("-0.000100000000000000"),
        "mark_price": Decimal("101.000000000000000000"),
        "rate_type": "regular",
    }


def instrument_row() -> dict[str, object]:
    return {
        "observed_at": datetime(2026, 8, 24, tzinfo=UTC),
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
