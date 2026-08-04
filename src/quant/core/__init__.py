"""回测、模拟交易和实盘共用的核心领域契约。"""

from quant.core.events import Bar, MarketSlice, Tick
from quant.core.instruments import InstrumentSpec, MarketType
from quant.core.intents import Intent, MarketOrderIntent, OrderSide, TargetPositionIntent
from quant.core.orders import Fill, Order, OrderStatus, OrderType, OrderUpdate
from quant.core.portfolio import PortfolioSnapshot, Position
from quant.core.strategy import BarDecision, CtaStrategy, StrategyContext

__all__ = [
    "Bar",
    "BarDecision",
    "CtaStrategy",
    "Fill",
    "InstrumentSpec",
    "Intent",
    "MarketOrderIntent",
    "MarketSlice",
    "MarketType",
    "Order",
    "OrderSide",
    "OrderStatus",
    "OrderType",
    "OrderUpdate",
    "PortfolioSnapshot",
    "Position",
    "StrategyContext",
    "TargetPositionIntent",
    "Tick",
]
