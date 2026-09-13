"""第一阶段历史 CTA 回测运行器。"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from decimal import Decimal

from quant.backtest.config import BacktestConfig
from quant.backtest.historical_feed import HistoricalFeed
from quant.backtest.records import KlineRecord
from quant.backtest.risk import PreTradeRiskManager, RiskDecisionStatus
from quant.backtest.simulated import SimBrokerGateway
from quant.backtest.trades import TradePlan, TradeRecord
from quant.core._validation import quantize_decimal
from quant.core.events import Bar
from quant.core.intents import Intent, MarketOrderIntent, OrderSide
from quant.core.ledger import FundingRecord, Ledger
from quant.core.orders import Fill, Order, OrderStatus, OrderUpdate, apply_order_update
from quant.core.portfolio import AccountSnapshot, Position
from quant.core.strategy import BarDecision, CtaStrategy, StrategyContext
from quant.core.trades import PositionEffect, PositionSide, TradeStatus


@dataclass(frozen=True, slots=True)
class BacktestResult:
    """回测完成后的订单、成交、交易与 K 线审计结果。"""

    orders: tuple[Order, ...]
    order_updates: tuple[OrderUpdate, ...]
    fills: tuple[Fill, ...]
    trade_records: tuple[TradeRecord, ...]
    kline_records: tuple[KlineRecord, ...]
    funding_records: tuple[FundingRecord, ...]
    final_portfolio: AccountSnapshot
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
    ) -> AccountSnapshot:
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
                position_side=PositionSide.LONG,
                average_entry_price=average_entry_price,
                realized_pnl=self.realized_pnls.get(symbol, Decimal("0")),
                unrealized_pnl=unrealized_pnl,
            )
            equity = quantize_decimal(equity + quantity * price)
        return AccountSnapshot(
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
        self._portfolio: AccountSnapshot | None = None
        self._history: list[Bar] = []
        self._quote_currency = quote_currency

    @property
    def now(self) -> datetime:
        """当前引擎事件时间。"""
        if self._now is None:
            raise RuntimeError("策略上下文尚未初始化")
        return self._now

    @property
    def portfolio(self) -> AccountSnapshot:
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

    def update(self, now: datetime, portfolio: AccountSnapshot) -> None:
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
        portfolio: _CashPortfolio | Ledger
        if (
            self._config.instrument is not None
            and self._config.instrument.market_type.value == "perpetual"
        ):
            portfolio = Ledger(
                initial_cash=self._config.initial_cash,
                quote_currency=self._config.quote_currency,
            )
        else:
            portfolio = _CashPortfolio(
                quote_currency=self._config.quote_currency,
                cash=self._config.initial_cash,
            )
        context = _BacktestContext(self._config.quote_currency)
        gateway = SimBrokerGateway(self._config)
        risk_manager = PreTradeRiskManager(
            self._config.risk_config,
            self._config.instrument,
            taker_fee_rate=self._config.taker_fee_rate,
            slippage_bps=self._config.slippage_bps,
        )
        orders: list[Order] = []
        order_updates: list[OrderUpdate] = []
        fills: list[Fill] = []
        trade_records: list[TradeRecord] = []
        kline_records: list[KlineRecord] = []
        pending_order_indexes: list[int] = []
        prices: dict[str, Decimal] = {}
        order_sequence = 0
        trade_sequence = 0
        active_trade: TradePlan | None = None
        last_bar: Bar | None = None

        initial_time = next(iter(self._feed)).open_time
        context.update(
            initial_time,
            portfolio.snapshot(initial_time, prices, open_order_ids=()),
        )
        self._strategy.on_init(context)
        self._strategy.on_start(context)

        for bar_sequence, bar in enumerate(self._feed, start=1):
            is_warmup = self._feed.is_warmup_sequence(bar_sequence)
            last_bar = bar
            aligned = self._feed.aligned_data[bar_sequence - 1] if self._feed.aligned_data else None
            open_mark_price = aligned.mark_price_bar.open if aligned is not None else bar.open
            close_mark_price = aligned.mark_price_bar.close if aligned is not None else bar.close
            active_trade, trade_sequence = self._process_pending_orders(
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
                trade_records,
                active_trade,
                trade_sequence,
                bar_sequence,
                open_mark_price,
            )
            active_trade = self._process_protective_exit(
                bar,
                bar_sequence,
                active_trade,
                context,
                portfolio,
                gateway,
                risk_manager,
                orders,
                order_updates,
                fills,
                trade_records,
                prices,
            )
            if isinstance(portfolio, Ledger) and aligned is not None:
                for event in aligned.funding_events:
                    portfolio.apply_funding(
                        funding_id=(f"funding:{bar.symbol}:{event.funding_time.isoformat()}"),
                        symbol=bar.symbol,
                        funding_time=event.funding_time,
                        funding_rate=event.funding_rate,
                        mark_price=event.mark_price,
                    )
            prices[bar.symbol] = close_mark_price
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
                    is_warmup=is_warmup,
                )
            )
            if not is_warmup:
                order_sequence = self._accept_intents(
                    intents,
                    bar,
                    context,
                    orders,
                    order_updates,
                    pending_order_indexes,
                    order_sequence,
                    active_trade,
                    risk_manager,
                )
            close_snapshot = portfolio.snapshot(
                bar.close_time,
                prices,
                self._open_order_ids(orders),
            )
            context.update(bar.close_time, close_snapshot)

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
            trade_records=tuple(trade_records),
            kline_records=tuple(kline_records),
            funding_records=(portfolio.funding_records if isinstance(portfolio, Ledger) else ()),
            final_portfolio=final_portfolio,
            config=self._config,
        )

    def _process_pending_orders(
        self,
        bar: Bar,
        context: _BacktestContext,
        portfolio: _CashPortfolio | Ledger,
        gateway: SimBrokerGateway,
        risk_manager: PreTradeRiskManager,
        orders: list[Order],
        order_updates: list[OrderUpdate],
        fills: list[Fill],
        pending_order_indexes: list[int],
        prices: dict[str, Decimal],
        trade_records: list[TradeRecord],
        active_trade: TradePlan | None,
        trade_sequence: int,
        bar_sequence: int,
        valuation_price: Decimal,
    ) -> tuple[TradePlan | None, int]:
        prices[bar.symbol] = valuation_price
        context.update(
            bar.open_time,
            portfolio.snapshot(bar.open_time, prices, self._open_order_ids(orders)),
        )
        current_pending = tuple(pending_order_indexes)
        pending_order_indexes.clear()
        for index in current_pending:
            order = orders[index]
            # A gap after order creation is a delayed executable point. Keep
            # the order pending until this first reliable bar, and preserve
            # the delay for audit/replay rather than treating it as expiry.
            delayed_seconds = 0
            delayed_bars = 0
            expected_execution_time = _expected_execution_time(order)
            if bar.open_time > expected_execution_time:
                delayed_seconds = int((bar.open_time - expected_execution_time).total_seconds())
                delayed_bars = max(1, delayed_seconds // _interval_seconds(bar.interval))
                order = replace(
                    order,
                    delayed_reason="missing_reliable_bar",
                    delayed_seconds=delayed_seconds,
                    delayed_bars=delayed_bars,
                )
                orders[index] = order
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
            creates_trade = order.stop_loss_pct is not None and order.take_profit_pct is not None
            if creates_trade:
                if active_trade is not None:
                    raise RuntimeError("当前 MVP 不支持同时存在多笔活动交易")
                trade_sequence += 1
                trade_id = f"bt-trade-{trade_sequence:08d}"
                order = replace(order, trade_id=trade_id)
                simulated_fill = replace(simulated_fill, trade_id=trade_id)
                orders[index] = order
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
            if order.position_effect is PositionEffect.CLOSE and active_trade is not None:
                record = trade_records[active_trade.record_index]
                entry_cost = record.entry_price * record.quantity + record.entry_fee
                price_pnl = (simulated_fill.price - record.entry_price) * record.quantity
                if record.position_side is PositionSide.SHORT:
                    price_pnl = -price_pnl
                net_return = quantize_decimal(
                    (price_pnl - record.entry_fee - simulated_fill.fee) / entry_cost
                )
                trade_records[active_trade.record_index] = replace(
                    record,
                    status=TradeStatus.CLOSED,
                    exit_trigger_bar_open_time=bar.open_time,
                    exit_time=simulated_fill.filled_at,
                    exit_price=simulated_fill.price,
                    exit_fee=simulated_fill.fee,
                    exit_reason=order.reason or "strategy_exit",
                    fill_assumption="strategy_exit_next_open",
                    return_rate=net_return,
                    holding_bars=bar_sequence - active_trade.entry_bar_sequence,
                    exit_intent_id=order.intent_id,
                    exit_client_order_id=order.client_order_id,
                    exit_broker_order_id=simulated_fill.broker_order_id,
                    exit_fill_id=simulated_fill.fill_id,
                    delayed_reason=order.delayed_reason,
                    delayed_from=(
                        _expected_execution_time(order)
                        if order.delayed_reason is not None
                        else None
                    ),
                    delayed_until=bar.open_time if order.delayed_reason is not None else None,
                    delayed_seconds=order.delayed_seconds,
                    delayed_bars=order.delayed_bars,
                )
                active_trade = None
            if creates_trade:
                source_bar_open_time = order.source_bar_open_time
                source_bar_close_time = order.source_bar_close_time
                stop_loss_pct = order.stop_loss_pct
                take_profit_pct = order.take_profit_pct
                assert source_bar_open_time is not None
                assert source_bar_close_time is not None
                assert stop_loss_pct is not None
                assert take_profit_pct is not None
                assert order.trade_id is not None
                if order.position_side is PositionSide.LONG:
                    stop_loss_price = quantize_decimal(
                        simulated_fill.price * (Decimal("1") - stop_loss_pct)
                    )
                    take_profit_price = quantize_decimal(
                        simulated_fill.price * (Decimal("1") + take_profit_pct)
                    )
                else:
                    stop_loss_price = quantize_decimal(
                        simulated_fill.price * (Decimal("1") + stop_loss_pct)
                    )
                    take_profit_price = quantize_decimal(
                        simulated_fill.price * (Decimal("1") - take_profit_pct)
                    )
                record = TradeRecord(
                    trade_id=order.trade_id,
                    symbol=order.symbol,
                    interval=order.source_interval or "",
                    position_side=order.position_side,
                    status=TradeStatus.OPEN,
                    entry_signal_bar_open_time=source_bar_open_time,
                    entry_signal_bar_close_time=source_bar_close_time,
                    entry_time=simulated_fill.filled_at,
                    entry_price=simulated_fill.price,
                    quantity=simulated_fill.quantity,
                    entry_fee=simulated_fill.fee,
                    entry_reason=order.reason or "entry",
                    stop_loss_price=stop_loss_price,
                    take_profit_price=take_profit_price,
                    entry_intent_id=order.intent_id,
                    entry_client_order_id=order.client_order_id,
                    entry_broker_order_id=simulated_fill.broker_order_id,
                    entry_fill_id=simulated_fill.fill_id,
                    delayed_reason=order.delayed_reason,
                    delayed_from=_expected_execution_time(order) if order.delayed_reason else None,
                    delayed_until=bar.open_time if order.delayed_reason else None,
                    delayed_seconds=order.delayed_seconds,
                    delayed_bars=order.delayed_bars,
                )
                trade_records.append(record)
                active_trade = TradePlan(
                    record_index=len(trade_records) - 1,
                    entry_order=order,
                    entry_fill=simulated_fill,
                    stop_loss_price=record.stop_loss_price,
                    take_profit_price=record.take_profit_price,
                    entry_bar_sequence=bar_sequence,
                )
        return active_trade, trade_sequence

    def _process_protective_exit(
        self,
        bar: Bar,
        bar_sequence: int,
        active_trade: TradePlan | None,
        context: _BacktestContext,
        portfolio: _CashPortfolio | Ledger,
        gateway: SimBrokerGateway,
        risk_manager: PreTradeRiskManager,
        orders: list[Order],
        order_updates: list[OrderUpdate],
        fills: list[Fill],
        trade_records: list[TradeRecord],
        prices: dict[str, Decimal],
    ) -> TradePlan | None:
        if active_trade is None:
            return None
        trigger = self._protective_trigger(bar, active_trade)
        # Platform-level protection is independent of strategy logic.  It is
        # evaluated at the first valid bar open on/after the deadline.
        deadline = active_trade.entry_fill.filled_at + timedelta(
            hours=float(self._config.max_holding_hours)
        )
        if trigger is None and bar.open_time >= deadline:
            trigger = (bar.open, "max_holding_time", "platform_max_holding_open")
        if trigger is None:
            return active_trade
        reference_price, exit_reason, fill_assumption = trigger
        exit_intent_id = f"{active_trade.entry_order.trade_id}-exit-intent"
        position_side = active_trade.entry_order.position_side
        order = Order(
            intent_id=exit_intent_id,
            client_order_id=f"{active_trade.entry_order.trade_id}-exit",
            symbol=bar.symbol,
            side=(OrderSide.SELL if position_side is PositionSide.LONG else OrderSide.BUY),
            position_side=position_side,
            position_effect=PositionEffect.CLOSE,
            quantity=active_trade.entry_fill.quantity,
            created_at=bar.open_time,
            source_bar_open_time=bar.open_time,
            source_bar_close_time=bar.close_time,
            source_interval=bar.interval,
            reason=exit_reason,
            trade_id=active_trade.entry_order.trade_id,
            strategy_name=self._strategy.name,
            strategy_version=self._strategy.version,
            decided_at=bar.open_time,
            source_event_time=bar.open_time,
            requested_quantity=active_trade.entry_fill.quantity,
        )
        submitted_update = OrderUpdate(
            client_order_id=order.client_order_id,
            status=OrderStatus.SUBMITTED,
            updated_at=bar.open_time,
        )
        order = apply_order_update(order, submitted_update)
        accepted_update = OrderUpdate(
            client_order_id=order.client_order_id,
            status=OrderStatus.ACCEPTED,
            updated_at=bar.open_time,
        )
        order = apply_order_update(order, accepted_update)
        orders.append(order)
        order_updates.append(submitted_update)
        order_updates.append(accepted_update)
        self._strategy.on_order(context, submitted_update)
        self._strategy.on_order(context, accepted_update)
        simulated_fill = gateway.fill_protective_exit(order, bar, reference_price)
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
            raise RuntimeError(f"保护性退出被风控拒绝：{decision.reason}")
        portfolio.apply_fill(simulated_fill)
        filled_update = OrderUpdate(
            client_order_id=order.client_order_id,
            status=OrderStatus.FILLED,
            updated_at=bar.open_time,
            broker_order_id=simulated_fill.broker_order_id,
            filled_quantity=simulated_fill.quantity,
        )
        orders[-1] = apply_order_update(order, filled_update)
        order_updates.append(filled_update)
        fills.append(simulated_fill)
        context.update(
            bar.open_time,
            portfolio.snapshot(bar.open_time, prices, self._open_order_ids(orders)),
        )
        self._strategy.on_order(context, filled_update)
        self._strategy.on_trade(context, simulated_fill)
        record = trade_records[active_trade.record_index]
        entry_cost = record.entry_price * record.quantity + record.entry_fee
        price_pnl = (simulated_fill.price - record.entry_price) * record.quantity
        if record.position_side is PositionSide.SHORT:
            price_pnl = -price_pnl
        net_return = quantize_decimal(
            (price_pnl - record.entry_fee - simulated_fill.fee) / entry_cost
        )
        trade_records[active_trade.record_index] = replace(
            record,
            status=TradeStatus.CLOSED,
            exit_trigger_bar_open_time=bar.open_time,
            exit_time=simulated_fill.filled_at,
            exit_price=simulated_fill.price,
            exit_fee=simulated_fill.fee,
            exit_reason=exit_reason,
            fill_assumption=fill_assumption,
            return_rate=net_return,
            holding_bars=bar_sequence - active_trade.entry_bar_sequence,
            exit_intent_id=exit_intent_id,
            exit_client_order_id=order.client_order_id,
            exit_broker_order_id=simulated_fill.broker_order_id,
            exit_fill_id=simulated_fill.fill_id,
        )
        return None

    @staticmethod
    def _protective_trigger(bar: Bar, trade: TradePlan) -> tuple[Decimal, str, str] | None:
        if trade.entry_order.position_side is PositionSide.SHORT:
            if bar.open >= trade.stop_loss_price:
                return bar.open, "stop_loss", "open_gap_stop"
            if bar.open <= trade.take_profit_price:
                return bar.open, "take_profit", "open_gap_take_profit"
            stop_hit = bar.high >= trade.stop_loss_price
            take_hit = bar.low <= trade.take_profit_price
            if stop_hit:
                assumption = "ohlc_stop_first" if take_hit else "ohlc_stop_loss"
                return trade.stop_loss_price, "stop_loss", assumption
            if take_hit:
                return trade.take_profit_price, "take_profit", "ohlc_take_profit"
            return None
        if bar.open <= trade.stop_loss_price:
            return bar.open, "stop_loss", "open_gap_stop"
        if bar.open >= trade.take_profit_price:
            return bar.open, "take_profit", "open_gap_take_profit"
        stop_hit = bar.low <= trade.stop_loss_price
        take_hit = bar.high >= trade.take_profit_price
        if stop_hit:
            assumption = "ohlc_stop_first" if take_hit else "ohlc_stop_loss"
            return trade.stop_loss_price, "stop_loss", assumption
        if take_hit:
            return trade.take_profit_price, "take_profit", "ohlc_take_profit"
        return None

    def _accept_intents(
        self,
        intents: list[Intent],
        bar: Bar,
        context: _BacktestContext,
        orders: list[Order],
        order_updates: list[OrderUpdate],
        pending_order_indexes: list[int],
        order_sequence: int,
        active_trade: TradePlan | None,
        risk_manager: PreTradeRiskManager,
    ) -> int:
        exit_pending = any(
            order.status == OrderStatus.ACCEPTED and order.position_effect is PositionEffect.CLOSE
            for order in orders
        )
        for intent in intents:
            if not isinstance(intent, MarketOrderIntent):
                raise ValueError("Phase 1 仅支持 MarketOrderIntent")
            if intent.symbol != self._feed.symbol:
                raise ValueError("意图标的必须与历史数据标的一致")
            if intent.decided_at != bar.close_time:
                raise ValueError("意图 decided_at 必须等于当前 Bar 的 close_time")
            if intent.source_event_time != bar.close_time:
                raise ValueError("意图 source_event_time 必须等于当前 Bar 的 close_time")
            requested_quantity = intent.quantity
            if (
                self._config.instrument is not None
                and self._config.instrument.market_type.value == "perpetual"
                and intent.position_effect is PositionEffect.OPEN
            ):
                runtime_decision = risk_manager.allow_new_entries(context.portfolio)
                sizing = (
                    runtime_decision
                    if runtime_decision.status == RiskDecisionStatus.REJECTED
                    else risk_manager.size_entry(
                        intent,
                        reference_price=bar.open,
                        account=context.portfolio,
                    )
                )
                if sizing.status == RiskDecisionStatus.REJECTED:
                    order_sequence += 1
                    rejected_order = Order(
                        intent_id=intent.intent_id,
                        client_order_id=f"bt-order-{order_sequence:08d}",
                        symbol=intent.symbol,
                        side=intent.side,
                        position_side=intent.position_side,
                        position_effect=intent.position_effect,
                        quantity=intent.quantity,
                        created_at=bar.close_time,
                        source_bar_open_time=bar.open_time,
                        source_bar_close_time=bar.close_time,
                        source_interval=bar.interval,
                        reason=intent.reason,
                        execution_algorithm=intent.execution_algorithm,
                        strategy_name=intent.strategy_name,
                        strategy_version=intent.strategy_version,
                        decided_at=intent.decided_at,
                        source_event_time=intent.source_event_time,
                        requested_quantity=requested_quantity,
                    )
                    submitted = OrderUpdate(
                        client_order_id=rejected_order.client_order_id,
                        status=OrderStatus.SUBMITTED,
                        updated_at=bar.close_time,
                    )
                    rejected_order = apply_order_update(rejected_order, submitted)
                    rejected = OrderUpdate(
                        client_order_id=rejected_order.client_order_id,
                        status=OrderStatus.REJECTED,
                        updated_at=bar.close_time,
                        reason=f"risk:{sizing.reason}",
                    )
                    orders.append(apply_order_update(rejected_order, rejected))
                    order_updates.extend((submitted, rejected))
                    self._strategy.on_order(context, submitted)
                    self._strategy.on_order(context, rejected)
                    continue
                assert sizing.approved_quantity is not None
                intent = replace(intent, quantity=sizing.approved_quantity)
            if any(order.intent_id == intent.intent_id for order in orders):
                raise ValueError("intent_id 不得重复")
            is_perpetual = (
                self._config.instrument is not None
                and self._config.instrument.market_type.value == "perpetual"
            )
            if intent.position_side is not PositionSide.LONG and not is_perpetual:
                raise ValueError("现货回归引擎不执行 short；永续执行由后续任务接入")
            if intent.position_effect is PositionEffect.OPEN and active_trade is not None:
                if exit_pending:
                    order_sequence = self._reject_intent(
                        intent,
                        bar,
                        context,
                        orders,
                        order_updates,
                        order_sequence,
                        "exit_pending",
                    )
                    continue
                raise ValueError("当前 MVP 不支持活动交易期间再次开仓")
            if intent.position_effect is PositionEffect.CLOSE and exit_pending:
                order_sequence = self._reject_intent(
                    intent,
                    bar,
                    context,
                    orders,
                    order_updates,
                    order_sequence,
                    "duplicate_exit_pending",
                )
                continue
            if intent.position_effect is PositionEffect.CLOSE and active_trade is not None:
                if intent.position_side is not active_trade.entry_order.position_side:
                    raise ValueError("exit position_side must match the active trade")
                if intent.quantity != active_trade.entry_fill.quantity:
                    raise ValueError("exit quantity must fully close the active trade")
            if intent.position_effect is PositionEffect.OPEN and any(
                order.status == OrderStatus.ACCEPTED
                and order.stop_loss_pct is not None
                and order.take_profit_pct is not None
                for order in orders
            ):
                raise ValueError("当前 MVP 不支持存在待入场订单时再次开仓")
            order_sequence += 1
            order = Order(
                intent_id=intent.intent_id,
                client_order_id=f"bt-order-{order_sequence:08d}",
                symbol=intent.symbol,
                side=intent.side,
                position_side=intent.position_side,
                position_effect=intent.position_effect,
                quantity=intent.quantity,
                created_at=bar.close_time,
                source_bar_open_time=bar.open_time,
                source_bar_close_time=bar.close_time,
                source_interval=bar.interval,
                reason=intent.reason,
                stop_loss_pct=intent.stop_loss_pct,
                take_profit_pct=intent.take_profit_pct,
                execution_algorithm=intent.execution_algorithm,
                trade_id=(
                    active_trade.entry_order.trade_id
                    if intent.position_effect is PositionEffect.CLOSE and active_trade is not None
                    else None
                ),
                strategy_name=intent.strategy_name,
                strategy_version=intent.strategy_version,
                decided_at=intent.decided_at,
                source_event_time=intent.source_event_time,
                requested_quantity=requested_quantity,
            )
            submitted_update = OrderUpdate(
                client_order_id=order.client_order_id,
                status=OrderStatus.SUBMITTED,
                updated_at=bar.close_time,
            )
            order = apply_order_update(order, submitted_update)
            accepted_update = OrderUpdate(
                client_order_id=order.client_order_id,
                status=OrderStatus.ACCEPTED,
                updated_at=bar.close_time,
            )
            order = apply_order_update(order, accepted_update)
            orders.append(order)
            order_updates.append(submitted_update)
            order_updates.append(accepted_update)
            pending_order_indexes.append(len(orders) - 1)
            self._strategy.on_order(context, submitted_update)
            self._strategy.on_order(context, accepted_update)
            if intent.position_effect is PositionEffect.CLOSE:
                exit_pending = True
        return order_sequence

    def _reject_intent(
        self,
        intent: MarketOrderIntent,
        bar: Bar,
        context: _BacktestContext,
        orders: list[Order],
        order_updates: list[OrderUpdate],
        order_sequence: int,
        reason: str,
    ) -> int:
        order_sequence += 1
        order = Order(
            intent_id=intent.intent_id,
            client_order_id=f"bt-order-{order_sequence:08d}",
            symbol=intent.symbol,
            side=intent.side,
            position_side=intent.position_side,
            position_effect=intent.position_effect,
            quantity=intent.quantity,
            created_at=bar.close_time,
            source_bar_open_time=bar.open_time,
            source_bar_close_time=bar.close_time,
            source_interval=bar.interval,
            reason=intent.reason,
            execution_algorithm=intent.execution_algorithm,
            strategy_name=intent.strategy_name,
            strategy_version=intent.strategy_version,
            decided_at=intent.decided_at,
            source_event_time=intent.source_event_time,
            requested_quantity=intent.quantity,
        )
        submitted = OrderUpdate(
            client_order_id=order.client_order_id,
            status=OrderStatus.SUBMITTED,
            updated_at=bar.close_time,
        )
        order = apply_order_update(order, submitted)
        rejected = OrderUpdate(
            client_order_id=order.client_order_id,
            status=OrderStatus.REJECTED,
            updated_at=bar.close_time,
            reason=reason,
        )
        orders.append(apply_order_update(order, rejected))
        order_updates.extend((submitted, rejected))
        self._strategy.on_order(context, submitted)
        self._strategy.on_order(context, rejected)
        return order_sequence

    def _expire_pending_orders(
        self,
        timestamp: datetime,
        context: _BacktestContext,
        orders: list[Order],
        order_updates: list[OrderUpdate],
        pending_order_indexes: list[int],
        portfolio: _CashPortfolio | Ledger,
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


def _interval_seconds(interval: str) -> int:
    """Return the replay interval duration used for delay accounting."""
    if interval.endswith("m") and interval[:-1].isdigit():
        return int(interval[:-1]) * 60
    if interval.endswith("h") and interval[:-1].isdigit():
        return int(interval[:-1]) * 3600
    if interval.endswith("d") and interval[:-1].isdigit():
        return int(interval[:-1]) * 86400
    raise ValueError(f"unsupported interval: {interval}")


def _expected_execution_time(order: Order) -> datetime:
    if order.source_bar_open_time is None or order.source_interval is None:
        return order.created_at
    return order.source_bar_open_time + timedelta(seconds=_interval_seconds(order.source_interval))
