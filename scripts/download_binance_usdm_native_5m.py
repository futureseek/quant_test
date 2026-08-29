"""Download the Binance-native USD-M 5m comparison archive."""

from __future__ import annotations

import argparse
from pathlib import Path

from quant.data import download_usdm_native_5m


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--data-root", type=Path, default=Path("data"))
    parser.add_argument("--symbol", default="BTCUSDT")
    parser.add_argument("--month", default="2026-07")
    parser.add_argument("--timeout", type=float, default=60.0)
    parser.add_argument("--max-attempts", type=int, default=3)
    args = parser.parse_args()
    result = download_usdm_native_5m(
        data_root=args.data_root,
        symbol=args.symbol,
        month=args.month,
        timeout_seconds=args.timeout,
        max_attempts=args.max_attempts,
    )
    state = "reused" if result.reused else "downloaded"
    print(f"native 5m {state}: sha256={result.sha256} path={result.content_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
