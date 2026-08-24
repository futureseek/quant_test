"""Download the controlled Binance USD-M raw monthly source set."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / "src"))

from quant.data.usdm_sources import download_usdm_raw_month  # noqa: E402


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--symbol", default="BTCUSDT")
    parser.add_argument("--interval", default="1m", choices=["1m"])
    parser.add_argument("--month", default="2026-07")
    parser.add_argument("--data-root", type=Path, default=PROJECT_ROOT / "data")
    parser.add_argument("--timeout", type=float, default=60.0)
    parser.add_argument("--max-attempts", type=int, default=3)
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    result = download_usdm_raw_month(
        data_root=args.data_root,
        symbol=args.symbol,
        interval=args.interval,
        month=args.month,
        timeout_seconds=args.timeout,
        max_attempts=args.max_attempts,
    )
    for name, artifact in (
        ("trade_klines", result.trade_klines),
        ("mark_price_klines", result.mark_price_klines),
        ("funding_rates", result.funding_rates),
        ("funding_rate_history", result.funding_rate_history),
        ("exchange_info", result.exchange_info),
    ):
        state = "reused" if artifact.reused else "downloaded"
        print(f"{name}: {state} sha256={artifact.sha256} path={artifact.content_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
