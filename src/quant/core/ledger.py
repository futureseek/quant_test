"""USDⓈ-M 单向逐仓内存账本。"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime
from decimal import Decimal

from quant.core._validation import (
    decimal_value,
    quantize_decimal,
    require_non_negative,
    require_positive,
)
from quant.core.orders import Fill
from quant.core.portfolio import AccountSnapshot, Position
from quant.core.trades import PositionEffect, PositionSide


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
        )
