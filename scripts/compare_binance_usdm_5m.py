"""Compare locally aggregated 5m Parquet with a Binance-native 5m file."""

from __future__ import annotations

import argparse
from pathlib import Path

import polars as pl

from quant.data import StandardDataType, compare_kline_frames, normalize_kline_archive


def _load_local(path: Path) -> pl.DataFrame:
    files = sorted(path.glob("*/data.parquet")) if path.is_dir() else [path]
    if not files or not all(item.is_file() for item in files):
        raise ValueError(f"no local Parquet found at {path}")
    return pl.concat([pl.read_parquet(item) for item in files])


def _load_native(path: Path, symbol: str) -> pl.DataFrame:
    if path.suffix.lower() == ".zip":
        return normalize_kline_archive(
            path.read_bytes(),
            symbol=symbol,
            interval="5m",
            data_type=StandardDataType.TRADE_KLINES,
        )
    return pl.read_parquet(path)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("local", type=Path)
    parser.add_argument("native", type=Path)
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument("--symbol", default="BTCUSDT")
    args = parser.parse_args()
    differences = compare_kline_frames(
        _load_local(args.local), _load_native(args.native, args.symbol)
    )
    args.report.parent.mkdir(parents=True, exist_ok=True)
    differences.write_csv(args.report)
    print(f"comparison differences: {differences.height}; report={args.report}")
    return 0 if differences.height == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
