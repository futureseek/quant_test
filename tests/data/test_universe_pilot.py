from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import polars as pl

from quant.data.contracts import MARK_PRICE_KLINE_CONTRACT, TRADE_KLINE_CONTRACT
from quant.data.standardization import PartitionSummary, StandardizationResult
from quant.data.universe_pilot import run_universe_pilot


@dataclass(frozen=True)
class Artifact:
    reused: bool


def test_pilot_records_success_failure_and_resumes_completed_items(tmp_path: Path) -> None:
    plan_path = tmp_path / "pilot.json"
    plan_path.write_text(
        json.dumps(
            {
                "status": "PLANNED",
                "symbols": ["BTCUSDT", "SOLUSDT"],
                "months": ["2026-08"],
            }
        ),
        encoding="utf-8",
    )
    calls: list[tuple[str, str]] = []

    def downloader(**kwargs):
        symbol, month = kwargs["symbol"], kwargs["month"]
        calls.append((symbol, month))
        if symbol == "SOLUSDT":
            raise ValueError("fixture failure")
        artifact = Artifact(reused=False)
        return SimpleNamespace(
            trade_klines=artifact,
            mark_price_klines=artifact,
            funding_rates=artifact,
            funding_rate_history=artifact,
            exchange_info=artifact,
        )

    def standardizer(**kwargs):
        write_one_day(kwargs["data_root"], kwargs["symbol"], kwargs["month"])
        summary = PartitionSummary(
            data_type=TRADE_KLINE_CONTRACT.data_type,
            path=tmp_path / "fixture.parquet",
            row_count=2,
            min_event_time=datetime(2026, 8, 1, tzinfo=UTC),
            max_event_time=datetime(2026, 8, 1, 0, 1, tzinfo=UTC),
            reused=False,
        )
        return StandardizationResult((summary,))

    def quality_validator(**kwargs):
        del kwargs
        return SimpleNamespace(
            path=tmp_path / "quality.json",
            report=SimpleNamespace(
                status="PASSED",
                blocking_issue_count=0,
                warning_count=1,
                rules=(),
            ),
        )

    first = run_universe_pilot(
        data_root=tmp_path / "data",
        universe_id="sha256:" + "a" * 64,
        pilot_plan_path=plan_path,
        output_root=tmp_path / "reports",
        downloader=downloader,
        standardizer=standardizer,
        quality_validator=quality_validator,
        inter_item_delay_seconds=0,
    )

    assert first.status == "PARTIAL"
    assert first.success_count == 1
    assert first.failure_count == 1
    assert first.total_standard_rows == 2
    assert first.total_aggregate_rows == 34
    assert calls == [("BTCUSDT", "2026-08"), ("SOLUSDT", "2026-08")]
    pilot_root = tmp_path / "data/pilots" / ("a" * 64) / "processed/binance/usdm"
    assert (pilot_root / "klines_5m/BTCUSDT/2026/08/01/data.parquet").is_file()
    assert not (tmp_path / "data/processed/binance/usdm/klines_5m/BTCUSDT").exists()

    second = run_universe_pilot(
        data_root=tmp_path / "data",
        universe_id="sha256:" + "a" * 64,
        pilot_plan_path=plan_path,
        output_root=tmp_path / "reports",
        symbols=("BTCUSDT",),
        downloader=downloader,
        standardizer=standardizer,
        quality_validator=quality_validator,
        inter_item_delay_seconds=0,
    )

    assert second.success_count == 1
    assert calls == [("BTCUSDT", "2026-08"), ("SOLUSDT", "2026-08")]


def write_one_day(data_root: Path, symbol: str, month: str) -> None:
    year, month_number = month.split("-")
    start = datetime(int(year), int(month_number), 1, tzinfo=UTC)
    common = {
        "exchange": "binance",
        "market_type": "perpetual",
        "symbol": symbol,
        "interval": "1m",
    }
    trade_rows: list[dict[str, object]] = []
    mark_rows: list[dict[str, object]] = []
    for minute in range(60):
        open_time = start.replace(minute=minute)
        close_time = (
            open_time.replace(minute=minute + 1)
            if minute < 59
            else open_time.replace(hour=1, minute=0)
        )
        trade_rows.append(
            {
                **common,
                "open_time": open_time,
                "close_time": close_time,
                "open": Decimal("10"),
                "high": Decimal("11"),
                "low": Decimal("9"),
                "close": Decimal("10"),
                "volume": Decimal("1"),
                "quote_volume": Decimal("10"),
                "trade_count": 1,
                "taker_buy_base_volume": Decimal("0.5"),
                "taker_buy_quote_volume": Decimal("5"),
            }
        )
        mark_rows.append(
            {
                **common,
                "open_time": open_time,
                "close_time": close_time,
                "open": Decimal("10"),
                "high": Decimal("11"),
                "low": Decimal("9"),
                "close": Decimal("10"),
            }
        )
    for name, rows, schema in (
        ("klines_1m", trade_rows, TRADE_KLINE_CONTRACT.schema),
        ("mark_price_klines_1m", mark_rows, MARK_PRICE_KLINE_CONTRACT.schema),
    ):
        target = data_root / "processed/binance/usdm" / name / symbol / year / month_number / "01"
        target.mkdir(parents=True, exist_ok=True)
        pl.DataFrame(rows, schema=schema, strict=True).write_parquet(target / "data.parquet")
