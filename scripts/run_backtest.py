"""CLI entry point for one configured backtest."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / "src"))

from quant.application import BacktestApplicationService, BacktestRequest  # noqa: E402
from quant.backtest.service import (  # noqa: E402
    _artifact_manifest,
    _data_manifest,
    run_backtest,
)

__all__ = ["_artifact_manifest", "_data_manifest", "run_backtest"]


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, default=PROJECT_ROOT / "configs" / "backtest.json")
    return parser.parse_args()


def main() -> int:
    result = BacktestApplicationService().run(BacktestRequest(parse_args().config))
    if not result.success:
        print(f"{result.error_code}: {result.error_message}", file=sys.stderr)
        return 1
    for name, path in result.artifacts.items():
        print(f"{name}: {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
