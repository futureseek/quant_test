from __future__ import annotations

import json
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

from quant.application.universes import UniverseCatalogService
from quant.data.universe import UniversePolicy, build_usdm_universe_observation
from tests.data.test_universe import RoutingFetcher, source_payloads


def test_discovers_proposal_candidates_and_pilot_status(tmp_path: Path) -> None:
    data_root = tmp_path / "data"
    proposal = build_usdm_universe_observation(
        data_root=data_root,
        policy=UniversePolicy(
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
        ),
        observed_at=datetime(2026, 9, 28, tzinfo=UTC),
        fetcher=RoutingFetcher(source_payloads()),
    )
    pilot_path = tmp_path / "reports/universe" / proposal.universe_id.removeprefix("sha256:")
    pilot_path.mkdir(parents=True)
    (pilot_path / "pilot_summary.json").write_text(
        json.dumps(
            {
                "universe_id": proposal.universe_id,
                "status": "PARTIAL",
                "success_count": 1,
                "failure_count": 1,
                "total_standard_rows": 100,
                "total_aggregate_rows": 20,
                "results": [
                    {"symbol": "SOLUSDT", "month": "2026-08", "status": "SUCCESS"},
                    {"symbol": "SOLUSDT", "month": "2026-07", "status": "FAILED"},
                ],
            }
        ),
        encoding="utf-8",
    )

    service = UniverseCatalogService(data_root=data_root, pilot_root=tmp_path / "reports/universe")
    catalog = service.discover()

    assert not catalog.invalid
    assert catalog.latest_proposal is not None
    assert catalog.latest_proposal.universe_id == proposal.universe_id
    pilot = catalog.pilot_for(proposal.universe_id)
    assert pilot is not None
    assert pilot.success_count == 1
    rows = service.candidate_rows(catalog.latest_proposal)
    assert {str(item["classification"]) for item in rows}.issubset(
        {"BENCHMARK", "ELIGIBLE", "WATCH"}
    )
