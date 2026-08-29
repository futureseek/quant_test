"""Build daily 5m/15m/1h USD-M Parquet partitions from the 1m facts."""

from __future__ import annotations

import argparse
from pathlib import Path

import polars as pl

from quant.data import aggregate_kline_frame, publish_aggregated_partition


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--data-root", type=Path, default=Path("data"))
    parser.add_argument("--symbol", default="BTCUSDT")
    parser.add_argument("--month", default="2026-07")
    parser.add_argument("--interval", required=True, choices=("5m", "15m", "1h"))
    parser.add_argument("--mark-price", action="store_true")
    parser.add_argument("--source-dataset-id", required=True)
    args = parser.parse_args()
    source_name = "mark_price_klines_1m" if args.mark_price else "klines_1m"
    target_name = (
        f"mark_price_klines_{args.interval}" if args.mark_price else f"klines_{args.interval}"
    )
    source_root = (
        args.data_root
        / "processed"
        / "binance"
        / "usdm"
        / source_name
        / args.symbol
        / "2026"
        / args.month[-2:]
    )
    target_root = (
        args.data_root
        / "processed"
        / "binance"
        / "usdm"
        / target_name
        / args.symbol
        / "2026"
        / args.month[-2:]
    )
    files = sorted(source_root.glob("*/data.parquet"))
    if not files:
        raise SystemExit(f"no 1m partitions found under {source_root}")
    total = 0
    for source in files:
        result = aggregate_kline_frame(pl.read_parquet(source), interval=args.interval)
        destination = target_root / source.parent.name
        publish_aggregated_partition(
            destination=destination,
            frame=result,
            source_path=source,
            source_dataset_id=args.source_dataset_id,
        )
        total += result.height
    print(f"aggregated {len(files)} days, {total} complete {args.interval} bars")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
