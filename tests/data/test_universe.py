from __future__ import annotations

import json
from dataclasses import replace
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from threading import Lock

import polars as pl
import pytest

from quant.data.raw_artifacts import HttpArtifactResponse
from quant.data.universe import (
    BOOK_TICKER_URL,
    EXCHANGE_INFO_URL,
    OPEN_INTEREST_URL,
    PREMIUM_INDEX_URL,
    TICKER_24H_URL,
    CandidateClassification,
    UniversePolicy,
    build_usdm_universe_observation,
    publish_research_universe,
    verify_universe_manifest,
)

OBSERVED_AT = datetime(2026, 9, 28, tzinfo=UTC)


class RoutingFetcher:
    def __init__(self, payloads: dict[str, object]) -> None:
        self.payloads = payloads
        self.calls: list[str] = []
        self.lock = Lock()

    def __call__(self, url: str, timeout_seconds: float, max_attempts: int) -> HttpArtifactResponse:
        del timeout_seconds, max_attempts
        with self.lock:
            self.calls.append(url)
        if url not in self.payloads:
            raise AssertionError(f"unexpected URL: {url}")
        return HttpArtifactResponse(
            url=url,
            content=(json.dumps(self.payloads[url], separators=(",", ":")) + "\n").encode(),
            status_code=200,
            headers={"content-type": "application/json"},
            attempt_count=1,
        )


def test_universe_observation_publishes_classification_and_manifest(tmp_path: Path) -> None:
    fetcher = RoutingFetcher(source_payloads())
    policy = exploration_policy()

    result = build_usdm_universe_observation(
        data_root=tmp_path / "data",
        policy=policy,
        observed_at=OBSERVED_AT,
        fetcher=fetcher,
    )

    assert result.observation_count == 5
    assert result.eligible_count == 1
    assert result.watch_count == 1
    assert result.excluded_count == 1
    assert result.pilot_symbols == ("BTCUSDT", "SOLUSDT")
    assert len(fetcher.calls) == 9
    assert result.universe_id.startswith("sha256:")

    candidates = pl.read_parquet(result.candidates_path)
    classifications = dict(candidates.select("symbol", "classification").iter_rows())
    assert classifications == {
        "BTCUSDT": CandidateClassification.BENCHMARK.value,
        "ILLIQUSDT": CandidateClassification.EXCLUDED.value,
        "NEWUSDT": CandidateClassification.INSUFFICIENT_HISTORY.value,
        "SOLUSDT": CandidateClassification.ELIGIBLE.value,
        "WATCHUSDT": CandidateClassification.WATCH.value,
    }
    excluded_reasons = candidates.filter(pl.col("symbol") == "ILLIQUSDT").item(0, "reasons")
    assert "insufficient_quote_volume" in excluded_reasons
    assert "spread_too_wide" in excluded_reasons

    pilot = json.loads(result.pilot_plan_path.read_text(encoding="utf-8"))
    assert pilot["status"] == "PLANNED"
    assert pilot["months"] == ["2026-06", "2026-07", "2026-08"]
    assert pilot["requires_human_confirmation"] is True

    verification = verify_universe_manifest(
        data_root=tmp_path / "data", universe_id=result.universe_id
    )
    assert verification.observation_count == 5
    assert verification.candidate_count == 5
    assert verification.member_count == 1


def test_same_observation_is_reused_without_network_and_policy_change_versions_universe(
    tmp_path: Path,
) -> None:
    data_root = tmp_path / "data"
    first = build_usdm_universe_observation(
        data_root=data_root,
        policy=exploration_policy(),
        observed_at=OBSERVED_AT,
        fetcher=RoutingFetcher(source_payloads()),
    )
    second_fetcher = RoutingFetcher({})
    second = build_usdm_universe_observation(
        data_root=data_root,
        policy=exploration_policy(),
        observed_at=OBSERVED_AT,
        fetcher=second_fetcher,
    )
    changed = build_usdm_universe_observation(
        data_root=data_root,
        policy=replace(
            exploration_policy(),
            policy_id="exploration_v2",
            max_spread_bps=Decimal("3"),
        ),
        observed_at=OBSERVED_AT,
        fetcher=second_fetcher,
    )

    assert second.reused is True
    assert second.universe_id == first.universe_id
    assert second_fetcher.calls == []
    assert changed.universe_id != first.universe_id


def test_tampered_universe_artifact_is_rejected(tmp_path: Path) -> None:
    data_root = tmp_path / "data"
    result = build_usdm_universe_observation(
        data_root=data_root,
        policy=exploration_policy(),
        observed_at=OBSERVED_AT,
        fetcher=RoutingFetcher(source_payloads()),
    )
    result.candidates_path.write_bytes(b"tampered")

    with pytest.raises(ValueError, match="哈希不一致"):
        verify_universe_manifest(data_root=data_root, universe_id=result.universe_id)


def test_formal_universe_requires_eligible_members_and_pilot_evidence(tmp_path: Path) -> None:
    data_root = tmp_path / "data"
    proposal = build_usdm_universe_observation(
        data_root=data_root,
        policy=exploration_policy(),
        observed_at=OBSERVED_AT,
        fetcher=RoutingFetcher(source_payloads()),
    )
    summary_path = tmp_path / "pilot_summary.json"
    summary_path.write_text(
        json.dumps(
            {
                "universe_id": proposal.universe_id,
                "results": [
                    {"symbol": "SOLUSDT", "month": "2026-06", "status": "SUCCESS"},
                    {"symbol": "SOLUSDT", "month": "2026-07", "status": "SUCCESS"},
                ],
            }
        ),
        encoding="utf-8",
    )

    publication = publish_research_universe(
        data_root=data_root,
        proposal_universe_id=proposal.universe_id,
        pilot_summary_path=summary_path,
        members=("SOLUSDT",),
        alias="alt_research_v1",
    )

    assert publication.members == ("SOLUSDT",)
    assert publication.benchmark_symbols == ("BTCUSDT",)
    assert publication.alias_path.is_file()
    verified = verify_universe_manifest(data_root=data_root, universe_id=publication.universe_id)
    assert verified.member_count == 1
    manifest = json.loads(publication.manifest_path.read_text(encoding="utf-8"))
    assert manifest["identity"]["status"] == "VERIFIED"
    assert manifest["identity"]["role"] == "formal_research"

    with pytest.raises(ValueError, match="ELIGIBLE"):
        publish_research_universe(
            data_root=data_root,
            proposal_universe_id=proposal.universe_id,
            pilot_summary_path=summary_path,
            members=("ILLIQUSDT",),
            alias="invalid",
        )

    summary_path.write_text(
        json.dumps(
            {
                "universe_id": proposal.universe_id,
                "results": [{"symbol": "SOLUSDT", "month": "2026-07", "status": "SUCCESS"}],
            }
        ),
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="成功月份不足"):
        publish_research_universe(
            data_root=data_root,
            proposal_universe_id=proposal.universe_id,
            pilot_summary_path=summary_path,
            members=("SOLUSDT",),
            alias="insufficient",
        )


def test_invalid_policy_and_incomplete_source_fail_closed(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="pilot_symbol_count"):
        replace(exploration_policy(), pilot_symbol_count=0)

    payloads = source_payloads()
    payloads.pop(f"{OPEN_INTEREST_URL}?symbol=SOLUSDT")
    with pytest.raises(AssertionError, match="unexpected URL"):
        build_usdm_universe_observation(
            data_root=tmp_path / "data",
            policy=exploration_policy(),
            observed_at=OBSERVED_AT,
            fetcher=RoutingFetcher(payloads),
        )


def exploration_policy() -> UniversePolicy:
    return UniversePolicy(
        policy_id="exploration_v1",
        min_listing_days=180,
        min_quote_volume_24h=Decimal("25000000"),
        max_spread_bps=Decimal("15"),
        min_range_bps_24h=Decimal("100"),
        max_abs_funding_rate=Decimal("0.003"),
        min_open_interest_value=Decimal("5000000"),
        max_minimum_order_notional=Decimal("25"),
        pilot_symbol_count=2,
        pilot_month_count=3,
        min_successful_pilot_months=2,
        benchmark_symbols=("BTCUSDT",),
    )


def source_payloads() -> dict[str, object]:
    symbols = [
        symbol_payload("BTCUSDT", "BTC", 1_568_000_000_000),
        symbol_payload("SOLUSDT", "SOL", 1_600_000_000_000),
        symbol_payload("WATCHUSDT", "WATCH", 1_600_000_000_000),
        symbol_payload("NEWUSDT", "NEW", 1_780_000_000_000),
        symbol_payload("ILLIQUSDT", "ILLIQ", 1_600_000_000_000),
    ]
    tickers = [
        ticker("BTCUSDT", "5000000000", "69000", "65000", 2_000_000),
        ticker("SOLUSDT", "800000000", "220", "200", 900_000),
        ticker("WATCHUSDT", "300000000", "10.03", "10", 500_000),
        ticker("NEWUSDT", "200000000", "2.2", "2", 200_000),
        ticker("ILLIQUSDT", "100000", "1.1", "1", 100),
    ]
    books = [
        book("BTCUSDT", "67000", "67000.1"),
        book("SOLUSDT", "210", "210.02"),
        book("WATCHUSDT", "10", "10.001"),
        book("NEWUSDT", "2.1", "2.1002"),
        book("ILLIQUSDT", "1", "1.1"),
    ]
    premiums = [
        premium("BTCUSDT", "67000", "0.0001"),
        premium("SOLUSDT", "210", "0.0001"),
        premium("WATCHUSDT", "10", "0.01"),
        premium("NEWUSDT", "2.1", "0.0001"),
        premium("ILLIQUSDT", "1.05", "0.0001"),
    ]
    payloads: dict[str, object] = {
        EXCHANGE_INFO_URL: {"serverTime": int(OBSERVED_AT.timestamp() * 1000), "symbols": symbols},
        TICKER_24H_URL: tickers,
        BOOK_TICKER_URL: books,
        PREMIUM_INDEX_URL: premiums,
    }
    oi_quantities = {
        "BTCUSDT": "500000",
        "SOLUSDT": "1000000",
        "WATCHUSDT": "1000000",
        "NEWUSDT": "3000000",
        "ILLIQUSDT": "1000",
    }
    for symbol, quantity in oi_quantities.items():
        payloads[f"{OPEN_INTEREST_URL}?symbol={symbol}"] = {
            "symbol": symbol,
            "openInterest": quantity,
            "time": int(OBSERVED_AT.timestamp() * 1000),
        }
    return payloads


def symbol_payload(symbol: str, base_asset: str, onboard_date: int) -> dict[str, object]:
    return {
        "symbol": symbol,
        "status": "TRADING",
        "contractType": "PERPETUAL",
        "onboardDate": onboard_date,
        "baseAsset": base_asset,
        "quoteAsset": "USDT",
        "marginAsset": "USDT",
        "orderTypes": ["LIMIT", "MARKET"],
        "filters": [
            {"filterType": "PRICE_FILTER", "tickSize": "0.0001"},
            {"filterType": "LOT_SIZE", "stepSize": "0.1", "minQty": "0.1"},
            {"filterType": "MIN_NOTIONAL", "notional": "5"},
        ],
    }


def ticker(symbol: str, quote_volume: str, high: str, low: str, count: int) -> dict[str, object]:
    return {
        "symbol": symbol,
        "quoteVolume": quote_volume,
        "highPrice": high,
        "lowPrice": low,
        "count": count,
    }


def book(symbol: str, bid: str, ask: str) -> dict[str, object]:
    return {"symbol": symbol, "bidPrice": bid, "askPrice": ask}


def premium(symbol: str, mark_price: str, funding_rate: str) -> dict[str, object]:
    return {
        "symbol": symbol,
        "markPrice": mark_price,
        "lastFundingRate": funding_rate,
        "nextFundingTime": int(datetime(2026, 9, 28, 8, tzinfo=UTC).timestamp() * 1000),
    }
