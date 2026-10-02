"""绩效更新的领域契约与稳定 Parquet 字段。"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from enum import StrEnum
from typing import Final, TypeAlias

import polars as pl

from quant.core.trades import PositionSide, TradeStatus

METRICS_SPEC_VERSION: Final = "1.1"
DECIMAL_TYPE: Final = pl.Decimal(precision=38, scale=6)
PolarsSchemaType: TypeAlias = pl.DataType | type[pl.DataType]

DAILY_EQUITY_SCHEMA: Final[dict[str, PolarsSchemaType]] = {
    "run_id": pl.String,
    "date": pl.Date,
    "quote_currency": pl.String,
    "initial_cash": pl.Decimal(precision=38, scale=6),
    "cash": pl.Decimal(precision=38, scale=6),
    "unrealized_pnl": pl.Decimal(precision=38, scale=6),
    "realized_pnl": pl.Decimal(precision=38, scale=6),
    "fees": pl.Decimal(precision=38, scale=6),
    "funding_cash_flow": pl.Decimal(precision=38, scale=6),
    "equity": pl.Decimal(precision=38, scale=6),
    "daily_return": pl.Decimal(precision=38, scale=6),
    "high_water_mark": pl.Decimal(precision=38, scale=6),
    "drawdown": pl.Decimal(precision=38, scale=6),
}


class TradeResult(StrEnum):
    """仅对已平仓交易定义的结果分类。"""

    WIN = "win"
    LOSS = "loss"
    BREAKEVEN = "breakeven"


TRADE_PERFORMANCE_SCHEMA: Final[dict[str, PolarsSchemaType]] = {
    "run_id": pl.String,
    "source_type": pl.String,
    "quote_currency": pl.String,
    "trade_id": pl.String,
    "symbol": pl.String,
    "interval": pl.String,
    "position_side": pl.String,
    "entry_order_side": pl.String,
    "exit_order_side": pl.String,
    "status": pl.String,
    "entry_signal_bartime": pl.Datetime("us", "UTC"),
    "entry_time": pl.Datetime("us", "UTC"),
    "entry_price": DECIMAL_TYPE,
    "quantity": DECIMAL_TYPE,
    "entry_notional": DECIMAL_TYPE,
    "entry_fee": DECIMAL_TYPE,
    "entry_reason": pl.String,
    "stop_loss_price": DECIMAL_TYPE,
    "take_profit_price": DECIMAL_TYPE,
    "exit_trigger_bartime": pl.Datetime("us", "UTC"),
    "exit_time": pl.Datetime("us", "UTC"),
    "exit_price": DECIMAL_TYPE,
    "exit_notional": DECIMAL_TYPE,
    "exit_fee": DECIMAL_TYPE,
    "exit_reason": pl.String,
    "fill_assumption": pl.String,
    "reported_return_rate": DECIMAL_TYPE,
    "calculated_return_rate": DECIMAL_TYPE,
    "gross_pnl": DECIMAL_TYPE,
    "total_fee": DECIMAL_TYPE,
    "net_pnl": DECIMAL_TYPE,
    "result": pl.String,
    "holding_bars": pl.Int64,
    "holding_seconds": pl.Int64,
}


PERFORMANCE_SUMMARY_SCHEMA: Final[dict[str, PolarsSchemaType]] = {
    "run_id": pl.String,
    "source_type": pl.String,
    "metrics_spec_version": pl.String,
    "generated_at": pl.Datetime("us", "UTC"),
    "symbol": pl.String,
    "interval": pl.String,
    "quote_currency": pl.String,
    "strategy_name": pl.String,
    "strategy_parameters_json": pl.String,
    "data_start": pl.Datetime("us", "UTC"),
    "data_end": pl.Datetime("us", "UTC"),
    "initial_cash": DECIMAL_TYPE,
    "trade_count": pl.Int64,
    "closed_trade_count": pl.Int64,
    "open_trade_count": pl.Int64,
    "winning_trade_count": pl.Int64,
    "losing_trade_count": pl.Int64,
    "breakeven_trade_count": pl.Int64,
    "take_profit_count": pl.Int64,
    "stop_loss_count": pl.Int64,
    "other_exit_count": pl.Int64,
    "closed_gross_pnl": DECIMAL_TYPE,
    "closed_total_fee": DECIMAL_TYPE,
    "closed_net_pnl": DECIMAL_TYPE,
    "win_rate": DECIMAL_TYPE,
    "profit_factor": DECIMAL_TYPE,
    "mean_return_rate": DECIMAL_TYPE,
    "average_win_return_rate": DECIMAL_TYPE,
    "average_loss_return_rate": DECIMAL_TYPE,
    "win_loss_payoff_ratio": DECIMAL_TYPE,
    "expectancy_net_pnl": DECIMAL_TYPE,
    "long_trade_count": pl.Int64,
    "short_trade_count": pl.Int64,
    "long_closed_net_pnl": DECIMAL_TYPE,
    "short_closed_net_pnl": DECIMAL_TYPE,
    "max_consecutive_wins": pl.Int64,
    "max_consecutive_losses": pl.Int64,
    "median_return_rate": DECIMAL_TYPE,
    "min_return_rate": DECIMAL_TYPE,
    "max_return_rate": DECIMAL_TYPE,
    "mean_holding_bars": DECIMAL_TYPE,
    "median_holding_bars": DECIMAL_TYPE,
    "min_holding_bars": pl.Int64,
    "max_holding_bars": pl.Int64,
    "exit_reason_counts_json": pl.String,
    "fill_assumption_counts_json": pl.String,
    "source_traderecord_sha256": pl.String,
    "ending_equity": DECIMAL_TYPE,
    "total_return": DECIMAL_TYPE,
    "annualized_return": DECIMAL_TYPE,
    "daily_volatility": DECIMAL_TYPE,
    "sharpe_ratio": DECIMAL_TYPE,
    "max_drawdown": DECIMAL_TYPE,
    "turnover": DECIMAL_TYPE,
}


@dataclass(frozen=True, slots=True)
class LoadedRunMetadata:
    """从回测运行快照读取且用于绩效归属的不可变元数据。"""

    run_id: str
    symbol: str
    interval: str
    quote_currency: str
    strategy_name: str
    strategy_parameters_json: str
    data_start: datetime
    data_end: datetime
    initial_cash: Decimal
    manifest_sha256: str


@dataclass(frozen=True, slots=True)
class RawTradeRecord:
    """从 traderecord.csv 校验并规范化后的单笔交易。"""

    trade_id: str
    symbol: str
    interval: str
    position_side: PositionSide
    entry_order_side: str
    exit_order_side: str
    status: TradeStatus
    entry_signal_bartime: datetime
    entry_time: datetime
    entry_price: Decimal
    quantity: Decimal
    entry_fee: Decimal
    entry_reason: str
    stop_loss_price: Decimal | None
    take_profit_price: Decimal | None
    exit_trigger_bartime: datetime | None
    exit_time: datetime | None
    exit_price: Decimal | None
    exit_fee: Decimal | None
    exit_reason: str | None
    fill_assumption: str | None
    reported_return_rate: Decimal | None
    holding_bars: int | None


@dataclass(frozen=True, slots=True)
class TradePerformanceRecord:
    """带单笔损益与归因字段的绩效明细记录。"""

    raw: RawTradeRecord
    entry_notional: Decimal
    exit_notional: Decimal | None
    gross_pnl: Decimal | None
    total_fee: Decimal | None
    net_pnl: Decimal | None
    calculated_return_rate: Decimal | None
    result: TradeResult | None
    holding_seconds: int | None

    def as_row(self, *, run_id: str, source_type: str, quote_currency: str) -> dict[str, object]:
        """转换为固定的 trade_performance Parquet 行。"""
        raw = self.raw
        return {
            "run_id": run_id,
            "source_type": source_type,
            "quote_currency": quote_currency,
            "trade_id": raw.trade_id,
            "symbol": raw.symbol,
            "interval": raw.interval,
            "position_side": raw.position_side.value,
            "entry_order_side": raw.entry_order_side,
            "exit_order_side": raw.exit_order_side,
            "status": raw.status.value,
            "entry_signal_bartime": raw.entry_signal_bartime,
            "entry_time": raw.entry_time,
            "entry_price": raw.entry_price,
            "quantity": raw.quantity,
            "entry_notional": self.entry_notional,
            "entry_fee": raw.entry_fee,
            "entry_reason": raw.entry_reason,
            "stop_loss_price": raw.stop_loss_price,
            "take_profit_price": raw.take_profit_price,
            "exit_trigger_bartime": raw.exit_trigger_bartime,
            "exit_time": raw.exit_time,
            "exit_price": raw.exit_price,
            "exit_notional": self.exit_notional,
            "exit_fee": raw.exit_fee,
            "exit_reason": raw.exit_reason,
            "fill_assumption": raw.fill_assumption,
            "reported_return_rate": raw.reported_return_rate,
            "calculated_return_rate": self.calculated_return_rate,
            "gross_pnl": self.gross_pnl,
            "total_fee": self.total_fee,
            "net_pnl": self.net_pnl,
            "result": None if self.result is None else self.result.value,
            "holding_bars": raw.holding_bars,
            "holding_seconds": self.holding_seconds,
        }
