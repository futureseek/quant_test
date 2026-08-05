"""按 JSON 任务配置运行回测并输出原始记录。"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / "src"))

from quant.backtest import (  # noqa: E402
    BacktestEngine,
    BacktestJobConfig,
    BacktestRecordWriter,
    HistoricalFeed,
)
from quant.strategies import create_strategy  # noqa: E402


def run_backtest(config_path: Path) -> dict[str, Path]:
    """执行一轮配置化回测，并返回生成的原始记录路径。"""
    job = BacktestJobConfig.from_json(config_path)
    if job.execution.instrument is None:
        raise ValueError("回测任务必须包含 instrument 配置")
    if job.execution.instrument.symbol != job.data.symbol:
        raise ValueError("instrument.symbol 必须与 data.symbol 一致")
    strategy = create_strategy(job.strategy_name, job.strategy_parameters)
    feed = HistoricalFeed.from_selection(job.data)
    result = BacktestEngine(feed, strategy, job.execution).run()
    return BacktestRecordWriter().write(
        result,
        job.output,
        symbol=job.data.symbol,
        interval=job.data.interval,
        feature_columns=strategy.feature_columns,
    )


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, default=PROJECT_ROOT / "configs" / "backtest.json")
    return parser.parse_args()


def main() -> int:
    paths = run_backtest(parse_args().config)
    for name, path in paths.items():
        print(f"{name}: {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
