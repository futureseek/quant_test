from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import polars as pl
import pytest

from quant.backtest import BacktestDataSelection, BacktestEngine, HistoricalFeed
from quant.core import (
    Bar,
    BarDecision,
    CtaStrategy,
    MarketOrderIntent,
    OrderSide,
    PositionEffect,
    PositionSide,
)
from quant.core.strategy import StrategyContext
from quant.data import aggregate_kline_frame, publish_aggregated_partition
from quant.data.contracts import (
    FUNDING_RATE_CONTRACT,
    INSTRUMENT_CONTRACT,
    MARK_PRICE_KLINE_CONTRACT,
    TRADE_KLINE_CONTRACT,
    StandardDataType,
    dataframe_from_rows,
)
from quant.data.dataset_manifest import (
    DatasetManifest,
    DatasetPartition,
    DatasetQualityReference,
    DatasetVerificationResult,
    VerifiedDataset,
)
from scripts.run_backtest import _data_manifest

from .test_runner import make_config

START = datetime(2026, 7, 1, tzinfo=UTC)
DATASET_ID = "sha256:" + "a" * 64


class WarmupStrategy(CtaStrategy):
    name = "warmup_test"
    feature_columns = ("history_size",)

    def on_bar(self, ctx: StrategyContext, bar: Bar) -> BarDecision:
        size = len(ctx.history(bar.symbol, bar.interval, 20))
        intents = ()
        if size <= 2:
            intents = (
                MarketOrderIntent(
                    intent_id=f"warmup:{bar.close_time.isoformat()}",
                    strategy_name=self.name,
                    strategy_version="1",
                    decided_at=ctx.now,
                    source_event_time=bar.close_time,
                    symbol=bar.symbol,
                    side=OrderSide.BUY,
                    position_side=PositionSide.LONG,
                    position_effect=PositionEffect.OPEN,
                    quantity="0.1",
                ),
            )
        return BarDecision(intents=intents, features={"history_size": Decimal(size)})


@pytest.fixture
def dataset_selection(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> BacktestDataSelection:
    data_root = tmp_path / "data"
    trade_path = data_root / "processed/binance/usdm/klines_1m/BTCUSDT/2026/07/01/data.parquet"
    mark_path = (
        data_root / "processed/binance/usdm/mark_price_klines_1m/BTCUSDT/2026/07/01/data.parquet"
    )
    funding_path = (
        data_root / "processed/binance/usdm/funding_rates/BTCUSDT/2026/07/01/data.parquet"
    )
    instrument_path = (
        data_root / "processed/binance/usdm/instruments/BTCUSDT/2026/08/24/data.parquet"
    )
    trade = dataframe_from_rows([_trade_row(index) for index in range(10)], TRADE_KLINE_CONTRACT)
    mark = dataframe_from_rows([_mark_row(index) for index in range(10)], MARK_PRICE_KLINE_CONTRACT)
    funding = dataframe_from_rows([_funding_row()], FUNDING_RATE_CONTRACT)
    instrument = dataframe_from_rows([_instrument_row()], INSTRUMENT_CONTRACT)
    for path, frame in (
        (trade_path, trade),
        (mark_path, mark),
        (funding_path, funding),
        (instrument_path, instrument),
    ):
        path.parent.mkdir(parents=True, exist_ok=True)
        frame.write_parquet(path)
    publish_aggregated_partition(
        destination=data_root / "processed/binance/usdm/klines_5m/BTCUSDT/2026/07/01",
        frame=aggregate_kline_frame(trade, interval="5m"),
        source_path=trade_path,
        source_dataset_id=DATASET_ID,
    )
    publish_aggregated_partition(
        destination=(data_root / "processed/binance/usdm/mark_price_klines_5m/BTCUSDT/2026/07/01"),
        frame=aggregate_kline_frame(mark, interval="5m"),
        source_path=mark_path,
        source_dataset_id=DATASET_ID,
    )
    partitions = tuple(
        _partition(data_root, data_type, path, event_column)
        for data_type, path, event_column in (
            (StandardDataType.TRADE_KLINES, trade_path, "open_time"),
            (StandardDataType.MARK_PRICE_KLINES, mark_path, "open_time"),
            (StandardDataType.FUNDING_RATES, funding_path, "funding_time"),
            (StandardDataType.INSTRUMENTS, instrument_path, "observed_at"),
        )
    )
    quality = DatasetQualityReference("data/quality.json", "c" * 64, "PASSED", 0, 0)
    manifest = DatasetManifest(
        schema_version=1,
        dataset_id=DATASET_ID,
        alias="fixture",
        created_at="2026-08-29T00:00:00+00:00",
        observation_cutoff=None,
        exchange="binance",
        market_type="perpetual",
        symbol="BTCUSDT",
        interval="1m",
        month="2026-07",
        universe_id="fixture_v1",
        status="verified",
        coverage={
            "start": START.isoformat(),
            "end": (START + timedelta(minutes=9)).isoformat(),
        },
        partitions=tuple(sorted(partitions, key=lambda item: (item.data_type, item.path))),
        quality_report=quality,
    )
    verification = DatasetVerificationResult(
        DATASET_ID,
        data_root / "metadata/datasets" / ("a" * 64) / "manifest.json",
        "b" * 64,
        4,
        22,
        0,
    )
    monkeypatch.setattr(
        "quant.backtest.historical_feed.load_verified_dataset",
        lambda **_kwargs: VerifiedDataset(manifest, verification),
    )
    return BacktestDataSelection(
        symbol="BTCUSDT",
        interval="5m",
        start=START + timedelta(minutes=5),
        end=START + timedelta(minutes=5),
        data_root=data_root,
        dataset_id=DATASET_ID,
        warmup_bars=1,
    )


def test_dataset_feed_is_deterministic_and_aligns_all_required_facts(
    dataset_selection: BacktestDataSelection,
) -> None:
    first = HistoricalFeed.from_dataset(dataset_selection)
    second = HistoricalFeed.from_dataset(dataset_selection)

    assert tuple(first) == tuple(second)
    assert first.warmup_bars == 1
    assert len(first.aligned_data) == 2
    assert first.aligned_data[0].mark_price_bar.open_time == START
    assert first.aligned_data[0].funding_events[0].funding_time == START + timedelta(minutes=5)
    assert first.aligned_data[0].instrument.contract_type == "PERPETUAL"
    assert first.provenance is not None
    assert first.provenance.dataset_id == DATASET_ID
    assert len(first.provenance.derived_partitions) == 2


def test_warmup_updates_features_but_cannot_submit_intents(
    dataset_selection: BacktestDataSelection,
) -> None:
    feed = HistoricalFeed.from_dataset(dataset_selection)
    result = BacktestEngine(
        feed,
        WarmupStrategy(),
        make_config("1000"),
    ).run()
    full_history_result = BacktestEngine(
        HistoricalFeed(tuple(feed)),
        WarmupStrategy(),
        make_config("1000"),
    ).run()

    assert [record.is_warmup for record in result.kline_records] == [True, False]
    assert result.kline_records[1].features["history_size"] == Decimal(2)
    assert result.kline_records[1].features == full_history_result.kline_records[1].features
    assert len(result.orders) == 1
    assert result.orders[0].created_at == START + timedelta(minutes=10)


def test_run_manifest_freezes_dataset_lineage(
    dataset_selection: BacktestDataSelection,
) -> None:
    feed = HistoricalFeed.from_dataset(dataset_selection)
    job = cast(Any, SimpleNamespace(data=dataset_selection))

    data = _data_manifest(job, feed)

    assert data["dataset_id"] == DATASET_ID
    assert data["manifest_sha256"] == "b" * 64
    assert data["warmup_bars"] == 1
    assert data["loaded_row_count"] == 2
    assert len(data["derived_partitions"]) == 2


def test_dataset_feed_rejects_tampered_derived_provenance(
    dataset_selection: BacktestDataSelection,
) -> None:
    assert dataset_selection.data_root is not None
    metadata_path = (
        dataset_selection.data_root
        / "processed/binance/usdm/klines_5m/BTCUSDT/2026/07/01/aggregation.json"
    )
    payload = json.loads(metadata_path.read_text(encoding="utf-8"))
    payload["source_dataset_id"] = "sha256:" + "f" * 64
    metadata_path.write_text(json.dumps(payload), encoding="utf-8")

    with pytest.raises(ValueError, match="不属于请求的 dataset_id"):
        HistoricalFeed.from_dataset(dataset_selection)


def test_dataset_feed_rejects_missing_manifest(tmp_path: Path) -> None:
    selection = BacktestDataSelection(
        symbol="BTCUSDT",
        interval="5m",
        start=START,
        end=START + timedelta(minutes=5),
        data_root=tmp_path / "data",
        dataset_id=DATASET_ID,
    )
    with pytest.raises(ValueError, match="Dataset Manifest"):
        HistoricalFeed.from_dataset(selection)


def _partition(
    data_root: Path,
    data_type: StandardDataType,
    path: Path,
    event_column: str,
) -> DatasetPartition:
    frame = pl.read_parquet(path)
    times = frame.get_column(event_column).to_list()
    return DatasetPartition(
        data_type=data_type.value,
        path=path.relative_to(data_root.parent).as_posix(),
        sha256=_sha256(path),
        normalization_path="data/normalization.json",
        normalization_sha256="d" * 64,
        row_count=frame.height,
        event_time_column=event_column,
        min_event_time=min(times).isoformat(),
        max_event_time=max(times).isoformat(),
    )


def _trade_row(index: int) -> dict[str, object]:
    timestamp = START + timedelta(minutes=index)
    price = Decimal(100 + index)
    return {
        "exchange": "binance",
        "market_type": "perpetual",
        "symbol": "BTCUSDT",
        "interval": "1m",
        "open_time": timestamp,
        "close_time": timestamp + timedelta(minutes=1),
        "open": price,
        "high": price + 1,
        "low": price - 1,
        "close": price,
        "volume": Decimal("1"),
        "quote_volume": price,
        "trade_count": 1,
        "taker_buy_base_volume": Decimal("0.5"),
        "taker_buy_quote_volume": price / 2,
    }


def _mark_row(index: int) -> dict[str, object]:
    trade = _trade_row(index)
    return {name: trade[name] for name in MARK_PRICE_KLINE_CONTRACT.schema}


def _funding_row() -> dict[str, object]:
    return {
        "exchange": "binance",
        "market_type": "perpetual",
        "symbol": "BTCUSDT",
        "funding_time": START + timedelta(minutes=5),
        "funding_rate": Decimal("0.0001"),
        "mark_price": Decimal("105"),
        "rate_type": "periodic",
    }


def _instrument_row() -> dict[str, object]:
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
        "price_tick": Decimal("0.1"),
        "quantity_step": Decimal("0.001"),
        "min_quantity": Decimal("0.001"),
        "min_notional": Decimal("5"),
        "supported_order_types": ["MARKET"],
        "raw_snapshot_sha256": "e" * 64,
    }


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()
