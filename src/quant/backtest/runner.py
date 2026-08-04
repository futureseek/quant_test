"""第一阶段历史 CTA 回测运行器。"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal

from quant.backtest.config import BacktestConfig
from quant.backtest.historical_feed import HistoricalFeed
from quant.backtest.records import KlineRecord
from quant.backtest.risk import PreTradeRiskManager, RiskDecisionStatus
from quant.backtest.simulated import SimBrokerGateway
from quant.core._validation import quantize_decimal
from quant.core.events import Bar
from quant.core.intents import Intent, MarketOrderIntent, OrderSide
from quant.core.orders import Fill, Order, OrderStatus, OrderUpdate, apply_order_update
from quant.core.portfolio import PortfolioSnapshot, Position
from quant.core.strategy import BarDecision, CtaStrategy, StrategyContext


@dataclass(frozen=True, slots=True)
class EquityPoint:
    """每根已闭合 K 线后的账户估值。"""

    timestamp: datetime
    cash: Decimal
    equity: Decimal


@dataclass(frozen=True, slots=True)
class BacktestResult:
    """含完整运行审计和基础绩效的内存回测结果。"""

    orders: tuple[Order, ...]
    order_updates: tuple[OrderUpdate, ...]
    fills: tuple[Fill, ...]
    kline_records: tuple[KlineRecord, ...]
    equity_curve: tuple[EquityPoint, ...]
    final_portfolio: PortfolioSnapshot
    config: BacktestConfig


@dataclass(slots=True)
class _CashPortfolio:
    """只供 Runner 使用的现货现金账户状态。"""

    quote_currency: str
    cash: Decimal
    quantities: dict[str, Decimal] = field(default_factory=dict)
    average_entry_prices: dict[str, Decimal] = field(default_factory=dict)
    realized_pnls: dict[str, Decimal] = field(default_factory=dict)

    def apply_fill(self, fill: Fill) -> None:
        """将已获风控批准的现货成交记入现金和持仓。"""
        notional = fill.quantity * fill.price
        current_quantity = self.quantities.get(fill.symbol, Decimal("0"))
        if fill.side == OrderSide.BUY:
            average_entry_price = self.average_entry_prices.get(fill.symbol, Decimal("0"))
            previous_cost = current_quantity * average_entry_price
            next_quantity = current_quantity + fill.quantity
            self.cash = quantize_decimal(self.cash - notional - fill.fee)
            self.quantities[fill.symbol] = next_quantity
            self.average_entry_prices[fill.symbol] = quantize_decimal(
                (previous_cost + notional + fill.fee) / next_quantity
            )
            return
        average_entry_price = self.average_entry_prices.get(fill.symbol, Decimal("0"))
        self.cash = quantize_decimal(self.cash + notional - fill.fee)
        next_quantity = current_quantity - fill.quantity
        self.quantities[fill.symbol] = next_quantity
        realized_pnl = (fill.price - average_entry_price) * fill.quantity - fill.fee
        self.realized_pnls[fill.symbol] = quantize_decimal(
            self.realized_pnls.get(fill.symbol, Decimal("0")) + realized_pnl
        )
        if next_quantity == 0:
            self.average_entry_prices.pop(fill.symbol, None)
        return None

    def snapshot(
        self,
        timestamp: datetime,
        prices: dict[str, Decimal],
        open_order_ids: tuple[str, ...],
    ) -> PortfolioSnapshot:
        """按最新可见价格创建不可变账户快照。"""
        positions: dict[str, Position] = {}
        equity = self.cash
        for symbol, quantity in self.quantities.items():
            if quantity == 0:
                continue
            price = prices.get(symbol)
            if price is None:
                raise ValueError(f"缺少 {symbol} 的估值价格")
            average_entry_price = self.average_entry_prices[symbol]
            unrealized_pnl = quantize_decimal((price - average_entry_price) * quantity)
            positions[symbol] = Position(
                symbol=symbol,
                quantity=quantity,
                average_entry_price=average_entry_price,
                realized_pnl=self.realized_pnls.get(symbol, Decimal("0")),
                unrealized_pnl=unrealized_pnl,
            )
            equity = quantize_decimal(equity + quantity * price)
        return PortfolioSnapshot(
            timestamp=timestamp,
            quote_currency=self.quote_currency,
            cash=self.cash,
            equity=equity,
            positions=positions,
            open_order_ids=open_order_ids,
        )


class _BacktestContext(StrategyContext):
    """回测过程中注入给策略的只读上下文。"""

    def __init__(self, quote_currency: str) -> None:
        self._now: datetime | None = None
        self._portfolio: PortfolioSnapshot | None = None
        self._history: list[Bar] = []
        self._quote_currency = quote_currency

    @property
    def now(self) -> datetime:
        """当前引擎事件时间。"""
        if self._now is None:
            raise RuntimeError("策略上下文尚未初始化")
        return self._now

    @property
    def portfolio(self) -> PortfolioSnapshot:
        """当前引擎事件对应的账户快照。"""
        if self._portfolio is None:
            raise RuntimeError("策略上下文尚未初始化")
        return self._portfolio

    def history(self, symbol: str, interval: str, bars: int) -> Sequence[Bar]:
        """返回截至当前时点的已闭合历史窗口。"""
        if bars <= 0:
            raise ValueError("bars 必须大于 0")
        return tuple(
            bar for bar in self._history if bar.symbol == symbol and bar.interval == interval
        )[-bars:]

    def update(self, now: datetime, portfolio: PortfolioSnapshot) -> None:
        """由引擎更新当前事件的可见状态。"""
        self._now = now
        self._portfolio = portfolio

    def append_closed_bar(self, bar: Bar) -> None:
        """在 on_bar 前记录该已闭合 K 线。"""
        self._history.append(bar)


class BacktestEngine:
    """单标的现货 cash-only 的最小 CTA 历史回测引擎。"""

    def __init__(
        self,
        feed: HistoricalFeed,
        strategy: CtaStrategy,
        config: BacktestConfig,
    ) -> None:
        self._feed = feed
        self._strategy = strategy
        self._config = config

    def run(self) -> BacktestResult:
        """运行确定性历史回测。"""
        portfolio = _CashPortfolio(
            quote_currency=self._config.quote_currency,
            cash=self._config.initial_cash,
        )
        context = _BacktestContext(self._config.quote_currency)
        gateway = SimBrokerGateway(self._config)
        risk_manager = PreTradeRiskManager(self._config.risk_config, self._config.instrument)
        orders: list[Order] = []
        order_updates: list[OrderUpdate] = []
        fills: list[Fill] = []
        kline_records: list[KlineRecord] = []
        pending_order_indexes: list[int] = []
        equity_curve: list[EquityPoint] = []
        prices: dict[str, Decimal] = {}
        order_sequence = 0
        last_bar: Bar | None = None

        initial_time = next(iter(self._feed)).open_time
        context.update(
            initial_time,
            portfolio.snapshot(initial_time, prices, open_order_ids=()),
        )
        self._strategy.on_init(context)
        self._strategy.on_start(context)

        for bar in self._feed:
            last_bar = bar
            self._process_pending_orders(
                bar,
                context,
                portfolio,
                gateway,
                risk_manager,
                orders,
                order_updates,
                fills,
                pending_order_indexes,
                prices,
            )
            prices[bar.symbol] = bar.close
            context.append_closed_bar(bar)
            context.update(
                bar.close_time,
                portfolio.snapshot(
                    bar.close_time,
                    prices,
                    self._open_order_ids(orders),
                ),
            )
            decision = self._strategy.on_bar(context, bar)
            if isinstance(decision, BarDecision):
                intents = list(decision.intents)
                features = decision.features
            else:
                intents = decision
                features = {}
            kline_records.append(
                KlineRecord(
                    event_sequence=len(kline_records) + 1,
                    bar=bar,
                    features=features,
                )
            )
            order_sequence = self._accept_intents(
                intents,
                bar,
                context,
                orders,
                order_updates,
                pending_order_indexes,
                order_sequence,
            )
            close_snapshot = portfolio.snapshot(
                bar.close_time,
                prices,
                self._open_order_ids(orders),
            )
            context.update(bar.close_time, close_snapshot)
            equity_curve.append(
                EquityPoint(
                    timestamp=bar.close_time,
                    cash=close_snapshot.cash,
                    equity=close_snapshot.equity,
                )
            )

        if last_bar is None:  # HistoricalFeed 已保证非空，仅用于类型完备性。
            raise RuntimeError("历史数据不能为空")
        self._expire_pending_orders(
            last_bar.close_time,
            context,
            orders,
            order_updates,
            pending_order_indexes,
            portfolio,
            prices,
        )
        final_portfolio = portfolio.snapshot(
            last_bar.close_time,
            prices,
            self._open_order_ids(orders),
        )
        context.update(last_bar.close_time, final_portfolio)
        self._strategy.on_stop(context)
        return BacktestResult(
            orders=tuple(orders),
            order_updates=tuple(order_updates),
            fills=tuple(fills),
            kline_records=tuple(kline_records),
            equity_curve=tuple(equity_curve),
            final_portfolio=final_portfolio,
            config=self._config,
        )

    def _process_pending_orders(
        self,
        bar: Bar,
        context: _BacktestContext,
        portfolio: _CashPortfolio,
        gateway: SimBrokerGateway,
        risk_manager: PreTradeRiskManager,
        orders: list[Order],
        order_updates: list[OrderUpdate],
        fills: list[Fill],
        pending_order_indexes: list[int],
        prices: dict[str, Decimal],
    ) -> None:
        prices[bar.symbol] = bar.open
        context.update(
            bar.open_time,
            portfolio.snapshot(bar.open_time, prices, self._open_order_ids(orders)),
        )
        current_pending = tuple(pending_order_indexes)
        pending_order_indexes.clear()
        for index in current_pending:
            order = orders[index]
            simulated_fill = gateway.fill_market_order(order, bar)
            decision = risk_manager.assess(
                order,
                simulated_fill,
                cash=portfolio.cash,
                current_quantity=portfolio.quantities.get(order.symbol, Decimal("0")),
                current_equity=portfolio.snapshot(
                    bar.open_time, prices, self._open_order_ids(orders)
                ).equity,
            )
            if decision.status == RiskDecisionStatus.REJECTED:
                update = OrderUpdate(
                    client_order_id=order.client_order_id,
                    status=OrderStatus.REJECTED,
                    updated_at=bar.open_time,
                    broker_order_id=simulated_fill.broker_order_id,
                    reason=decision.reason,
                )
                orders[index] = apply_order_update(order, update)
                order_updates.append(update)
                context.update(
                    bar.open_time,
                    portfolio.snapshot(bar.open_time, prices, self._open_order_ids(orders)),
                )
                self._strategy.on_order(context, update)
                continue
            portfolio.apply_fill(simulated_fill)
            fill_update = OrderUpdate(
                client_order_id=order.client_order_id,
                status=OrderStatus.FILLED,
                updated_at=bar.open_time,
                broker_order_id=simulated_fill.broker_order_id,
                filled_quantity=simulated_fill.quantity,
            )
            orders[index] = apply_order_update(order, fill_update)
            order_updates.append(fill_update)
            fills.append(simulated_fill)
            context.update(
                bar.open_time,
                portfolio.snapshot(bar.open_time, prices, self._open_order_ids(orders)),
            )
            self._strategy.on_order(context, fill_update)
            self._strategy.on_trade(context, simulated_fill)

    def _accept_intents(
        self,
        intents: list[Intent],
        bar: Bar,
        context: _BacktestContext,
        orders: list[Order],
        order_updates: list[OrderUpdate],
        pending_order_indexes: list[int],
        order_sequence: int,
    ) -> int:
        for intent in intents:
            if not isinstance(intent, MarketOrderIntent):
                raise ValueError("Phase 1 仅支持 MarketOrderIntent")
            if intent.symbol != self._feed.symbol:
                raise ValueError("意图标的必须与历史数据标的一致")
            if intent.decided_at != bar.close_time:
                raise ValueError("意图 decided_at 必须等于当前 Bar 的 close_time")
            order_sequence += 1
            order = Order(
                intent_id=intent.intent_id,
                symbol=intent.symbol,
                side=intent.side,
                quantity=intent.quantity,
                submitted_at=bar.close_time,
                client_order_id=f"bt-order-{order_sequence:08d}",
                source_bar_open_time=bar.open_time,
                source_bar_close_time=bar.close_time,
                source_interval=bar.interval,
                reason=intent.reason,
            )
            accepted_update = OrderUpdate(
                client_order_id=order.client_order_id,
                status=OrderStatus.ACCEPTED,
                updated_at=bar.close_time,
            )
            order = apply_order_update(order, accepted_update)
            orders.append(order)
            order_updates.append(accepted_update)
            pending_order_indexes.append(len(orders) - 1)
            self._strategy.on_order(context, accepted_update)
        return order_sequence

    def _expire_pending_orders(
        self,
        timestamp: datetime,
        context: _BacktestContext,
        orders: list[Order],
        order_updates: list[OrderUpdate],
        pending_order_indexes: list[int],
        portfolio: _CashPortfolio,
        prices: dict[str, Decimal],
    ) -> None:
        for index in pending_order_indexes:
            order = orders[index]
            update = OrderUpdate(
                client_order_id=order.client_order_id,
                status=OrderStatus.EXPIRED,
                updated_at=timestamp,
                reason="no_next_bar",
            )
            orders[index] = apply_order_update(order, update)
            order_updates.append(update)
            context.update(
                timestamp,
                portfolio.snapshot(timestamp, prices, self._open_order_ids(orders)),
            )
            self._strategy.on_order(context, update)
        pending_order_indexes.clear()

    @staticmethod
    def _open_order_ids(orders: list[Order]) -> tuple[str, ...]:
        return tuple(
            order.client_order_id for order in orders if order.status == OrderStatus.ACCEPTED
        )
