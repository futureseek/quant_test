"""USDⓈ-M 单向逐仓内存账本。"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal

from quant.core._validation import (
    decimal_value,
    quantize_decimal,
    require_non_blank,
    require_non_negative,
    require_positive,
    require_utc,
)
from quant.core.orders import Fill
from quant.core.portfolio import AccountSnapshot, Position
from quant.core.trades import TRADING_CONTRACT_SCHEMA_VERSION, PositionEffect, PositionSide


@dataclass(frozen=True, slots=True)
class FundingRecord:
    """一次官方资金费率事件的不可变账本结果。"""

    funding_id: str
    symbol: str
    funding_time: datetime
    funding_rate: Decimal
    mark_price: Decimal
    position_side: PositionSide | None
    position_quantity: Decimal
    notional: Decimal
    cash_flow: Decimal
    schema_version: int = TRADING_CONTRACT_SCHEMA_VERSION

    def __post_init__(self) -> None:
        if self.schema_version != TRADING_CONTRACT_SCHEMA_VERSION:
            raise ValueError("FundingRecord schema_version 不受支持")
        require_non_blank(self.funding_id, "funding_id")
        require_non_blank(self.symbol, "symbol")
        require_utc(self.funding_time, "funding_time")


class Ledger:
    """维护现金、单向持仓、保证金和标记价格估值。"""

    def __init__(
        self,
        *,
        initial_cash: Decimal,
        quote_currency: str = "USDT",
        leverage: Decimal = Decimal("1"),
        max_leverage: Decimal = Decimal("125"),
    ) -> None:
        self.cash = decimal_value(initial_cash, "initial_cash")
        require_non_negative(self.cash, "initial_cash")
        self.quote_currency = quote_currency
        self.leverage = decimal_value(leverage, "leverage")
        self.max_leverage = decimal_value(max_leverage, "max_leverage")
        require_positive(self.leverage, "leverage")
        require_positive(self.max_leverage, "max_leverage")
        if self.leverage > self.max_leverage:
            raise ValueError("leverage 超过最大杠杆")
        self._positions: dict[str, Position] = {}
        self._realized: dict[str, Decimal] = {}
        self._seen_fill_ids: set[str] = set()
        self._cumulative_fee = Decimal("0")
        self._funding_records: dict[str, FundingRecord] = {}

    @property
    def quantities(self) -> Mapping[str, Decimal]:
        """当前各标的持仓数量，供风控读取。"""
        return {symbol: position.quantity for symbol, position in self._positions.items()}

    def apply_fill(self, fill: Fill) -> None:
        """将一笔成交记入账本；重复 Fill 幂等忽略。"""
        if fill.fill_id in self._seen_fill_ids:
            return
        current = self._positions.get(fill.symbol)
        fee = fill.fee
        next_cash = self.cash - fee
        if next_cash < 0:
            raise ValueError("手续费导致现金不足")
        if fill.position_effect is PositionEffect.OPEN:
            if current is not None and current.quantity != 0:
                raise ValueError("同一合约已有活动持仓")
            required_margin = fill.price * fill.quantity / self.leverage
            if next_cash < required_margin:
                raise ValueError("可用保证金不足")
            self._positions[fill.symbol] = Position(
                symbol=fill.symbol,
                quantity=fill.quantity,
                position_side=fill.position_side,
                average_entry_price=fill.price,
                realized_pnl=self._realized.get(fill.symbol, Decimal("0")),
            )
            self.cash = quantize_decimal(next_cash)
        else:
            if current is None or current.quantity == 0:
                raise ValueError("空仓不得平仓")
            if current.position_side is not fill.position_side:
                raise ValueError("平仓方向与当前持仓不一致")
            if fill.quantity > current.quantity:
                raise ValueError("平仓数量超过当前持仓")
            assert current.average_entry_price is not None
            price_delta = (
                fill.price - current.average_entry_price
                if current.position_side is PositionSide.LONG
                else current.average_entry_price - fill.price
            )
            realized = quantize_decimal(
                self._realized.get(fill.symbol, Decimal("0")) + price_delta * fill.quantity
            )
            self._realized[fill.symbol] = realized
            remaining = current.quantity - fill.quantity
            self.cash = quantize_decimal(next_cash + price_delta * fill.quantity)
            if remaining == 0:
                self._positions.pop(fill.symbol)
            else:
                self._positions[fill.symbol] = Position(
                    symbol=fill.symbol,
                    quantity=remaining,
                    position_side=current.position_side,
                    average_entry_price=current.average_entry_price,
                    realized_pnl=realized,
                )
        self._seen_fill_ids.add(fill.fill_id)
        self._cumulative_fee = quantize_decimal(self._cumulative_fee + fill.fee)

    @property
    def funding_records(self) -> tuple[FundingRecord, ...]:
        """按处理顺序返回资金费率流水。"""
        return tuple(self._funding_records.values())

    def apply_funding(
        self,
        *,
        funding_id: str,
        symbol: str,
        funding_time: datetime,
        funding_rate: Decimal,
        mark_price: Decimal,
    ) -> FundingRecord:
        """按官方资金时间和标记价格结算一次资金费率。"""
        rate = decimal_value(funding_rate, "funding_rate")
        mark = decimal_value(mark_price, "mark_price")
        require_positive(mark, "mark_price")
        existing = self._funding_records.get(funding_id)
        if existing is not None:
            if (
                existing.symbol != symbol
                or existing.funding_time != funding_time
                or existing.funding_rate != rate
                or existing.mark_price != mark
            ):
                raise ValueError("funding_id 对应的资金事件内容冲突")
            return existing
        position = self._positions.get(symbol)
        quantity = Decimal("0") if position is None else position.quantity
        notional = quantize_decimal(quantity * mark)
        cash_flow = Decimal("0")
        position_side = None if position is None else position.position_side
        if position_side is not None:
            signed_payment = notional * rate
            cash_flow = quantize_decimal(
                -signed_payment if position_side is PositionSide.LONG else signed_payment
            )
        record = FundingRecord(
            funding_id=funding_id,
            symbol=symbol,
            funding_time=funding_time,
            funding_rate=rate,
            mark_price=mark,
            position_side=position_side,
            position_quantity=quantity,
            notional=notional,
            cash_flow=cash_flow,
        )
        next_cash = quantize_decimal(self.cash + cash_flow)
        if next_cash < 0:
            raise ValueError("资金费率结算导致现金为负")
        self.cash = next_cash
        self._funding_records[funding_id] = record
        return record

    def snapshot(
        self,
        timestamp: datetime,
        mark_prices: Mapping[str, Decimal],
        open_order_ids: tuple[str, ...] = (),
    ) -> AccountSnapshot:
        """按标记价格生成账户快照。"""
        positions: dict[str, Position] = {}
        unrealized_total = Decimal("0")
        margin_used = Decimal("0")
        notional_exposure = Decimal("0")
        for symbol, position in self._positions.items():
            mark = mark_prices.get(symbol)
            if mark is None:
                raise ValueError(f"缺少 {symbol} 的估值价格")
            mark = decimal_value(mark, f"{symbol}.mark_price")
            require_positive(mark, f"{symbol}.mark_price")
            assert position.average_entry_price is not None
            delta = (
                mark - position.average_entry_price
                if position.position_side is PositionSide.LONG
                else position.average_entry_price - mark
            )
            unrealized = quantize_decimal(delta * position.quantity)
            notional = quantize_decimal(mark * position.quantity)
            positions[symbol] = Position(
                symbol=symbol,
                quantity=position.quantity,
                position_side=position.position_side,
                average_entry_price=position.average_entry_price,
                realized_pnl=self._realized.get(symbol, Decimal("0")),
                unrealized_pnl=unrealized,
            )
            unrealized_total += unrealized
            notional_exposure += notional
            margin_used += position.average_entry_price * position.quantity / self.leverage
        equity = quantize_decimal(self.cash + unrealized_total)
        margin_used = quantize_decimal(margin_used)
        available_margin = quantize_decimal(equity - margin_used)
        require_non_negative(available_margin, "available_margin")
        funding_income = quantize_decimal(
            sum(
                (
                    record.cash_flow
                    for record in self._funding_records.values()
                    if record.cash_flow > 0
                ),
                Decimal("0"),
            )
        )
        funding_expense = quantize_decimal(
            -sum(
                (
                    record.cash_flow
                    for record in self._funding_records.values()
                    if record.cash_flow < 0
                ),
                Decimal("0"),
            )
        )
        return AccountSnapshot(
            timestamp=timestamp,
            quote_currency=self.quote_currency,
            cash=self.cash,
            equity=equity,
            positions=positions,
            open_order_ids=open_order_ids,
            margin_used=margin_used,
            available_margin=available_margin,
            notional_exposure=quantize_decimal(notional_exposure),
            realized_pnl=quantize_decimal(sum(self._realized.values(), Decimal("0"))),
            unrealized_pnl=quantize_decimal(unrealized_total),
            cumulative_fee=self._cumulative_fee,
            funding_income=funding_income,
            funding_expense=funding_expense,
            net_funding=quantize_decimal(funding_income - funding_expense),
        )
