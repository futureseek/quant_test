"""Compare locally aggregated 5m Parquet with a Binance-native 5m file."""

from __future__ import annotations

import argparse
from pathlib import Path

import polars as pl

from quant.data import compare_kline_frames


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("local", type=Path)
    parser.add_argument("native", type=Path)
    parser.add_argument("--report", type=Path, required=True)
    args = parser.parse_args()
    differences = compare_kline_frames(pl.read_parquet(args.local), pl.read_parquet(args.native))
    args.report.parent.mkdir(parents=True, exist_ok=True)
    differences.write_csv(args.report)
    print(f"comparison differences: {differences.height}; report={args.report}")
    return 0 if differences.height == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
