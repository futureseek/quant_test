"""历史回测运行器与后续成本、绩效计算模块。"""

from quant.backtest.config import (
    BacktestConfig,
    BacktestDataSelection,
    BacktestJobConfig,
    BacktestOutputConfig,
)
from quant.backtest.execution import (
    ExecutionAlgorithm,
    ExecutionDecision,
    ImmediateMarketExecution,
    create_execution_algorithm,
)
from quant.backtest.historical_feed import (
    AlignedMarketData,
    DatasetFeedProvenance,
    DerivedPartitionReference,
    FundingRateEvent,
    HistoricalFeed,
    InstrumentRulesSnapshot,
)
from quant.backtest.records import BacktestRecordWriter, KlineRecord, validate_run_directory
from quant.backtest.risk import RiskConfig
from quant.backtest.runner import BacktestEngine, BacktestResult
from quant.backtest.service import run_backtest
from quant.backtest.trades import TradeRecord
from quant.core.trades import TradeStatus

__all__ = [
    "BacktestConfig",
    "BacktestDataSelection",
    "BacktestEngine",
    "BacktestResult",
    "HistoricalFeed",
    "ExecutionAlgorithm",
    "ExecutionDecision",
    "ImmediateMarketExecution",
    "create_execution_algorithm",
    "BacktestRecordWriter",
    "KlineRecord",
    "BacktestJobConfig",
    "BacktestOutputConfig",
    "AlignedMarketData",
    "DatasetFeedProvenance",
    "DerivedPartitionReference",
    "FundingRateEvent",
    "InstrumentRulesSnapshot",
    "RiskConfig",
    "TradeRecord",
    "TradeStatus",
    "validate_run_directory",
    "run_backtest",
]
