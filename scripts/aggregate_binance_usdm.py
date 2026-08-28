"""Aggregate one USD-M 1m Parquet file to a deterministic higher interval."""

from __future__ import annotations

import argparse
from pathlib import Path

import polars as pl

from quant.data import aggregate_kline_frame


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("input", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--interval", required=True, choices=("5m", "15m", "1h"))
    args = parser.parse_args()
    result = aggregate_kline_frame(pl.read_parquet(args.input), interval=args.interval)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    result.write_parquet(args.output)
    print(f"aggregated {result.height} complete bars to {args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
