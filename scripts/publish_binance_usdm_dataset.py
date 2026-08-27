"""Publish a passing standardized USD-M month as a content-addressed dataset."""

from __future__ import annotations

import argparse
from pathlib import Path

from quant.data import publish_usdm_dataset


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-root", type=Path, default=Path("data"))
    parser.add_argument("--symbol", default="BTCUSDT")
    parser.add_argument("--interval", default="1m", choices=["1m"])
    parser.add_argument("--month", default="2026-07")
    parser.add_argument("--universe-id", required=True)
    parser.add_argument("--alias", required=True)
    parser.add_argument("--quality-report", type=Path)
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    result = publish_usdm_dataset(
        data_root=args.data_root,
        symbol=args.symbol,
        interval=args.interval,
        month=args.month,
        universe_id=args.universe_id,
        alias=args.alias,
        quality_report_path=args.quality_report,
    )
    state = "reused" if result.reused else "published"
    print(f"dataset {state}: {result.manifest.dataset_id}")
    print(f"manifest: {result.manifest_path}")
    print(f"manifest_sha256: {result.manifest_sha256}")
    print(f"alias: {result.alias_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
