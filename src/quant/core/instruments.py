"""交易标的与交易所规则模型。"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from enum import StrEnum
from typing import Final

from quant.core._validation import decimal_value, require_non_blank, require_positive

INSTRUMENT_SCHEMA_VERSION: Final = 1


class MarketType(StrEnum):
    """交易市场类别。"""

    SPOT = "spot"
    PERPETUAL = "perpetual"


@dataclass(frozen=True, slots=True)
class InstrumentSpec:
    """由数据/交易所适配器提供的标的交易规则。"""

    symbol: str
    base_currency: str
    quote_currency: str
    market_type: MarketType
    price_tick_size: Decimal
    quantity_step: Decimal
    min_quantity: Decimal
    min_notional: Decimal
    contract_type: str | None = None
    margin_asset: str | None = None
    schema_version: int = INSTRUMENT_SCHEMA_VERSION

    def __post_init__(self) -> None:
        if self.schema_version != INSTRUMENT_SCHEMA_VERSION:
            raise ValueError("InstrumentSpec schema_version 不受支持")
        for field_name in ("symbol", "base_currency", "quote_currency"):
            require_non_blank(getattr(self, field_name), field_name)
        object.__setattr__(self, "market_type", MarketType(self.market_type))
        for field_name in ("price_tick_size", "quantity_step", "min_quantity", "min_notional"):
            converted = decimal_value(getattr(self, field_name), field_name)
            object.__setattr__(self, field_name, converted)
            require_positive(converted, field_name)
        if self.market_type is MarketType.PERPETUAL:
            for field_name in ("contract_type", "margin_asset"):
                value = getattr(self, field_name)
                if value is None:
                    raise ValueError(f"永续 InstrumentSpec 必须提供 {field_name}")
                require_non_blank(value, field_name)
            if self.contract_type != "PERPETUAL":
                raise ValueError("USDⓈ-M 永续 contract_type 必须为 PERPETUAL")
            if self.margin_asset != self.quote_currency:
                raise ValueError("首版 USDⓈ-M 永续 margin_asset 必须等于 quote_currency")

    def validate_quantity(self, quantity: Decimal) -> None:
        """验证数量是否满足最小值和步长。"""
        normalized = decimal_value(quantity, "quantity")
        if normalized < self.min_quantity:
            raise ValueError("quantity 小于最小下单数量")
        if normalized % self.quantity_step != 0:
            raise ValueError("quantity 不符合数量步长")

    def validate_price(self, price: Decimal) -> None:
        """验证价格是否满足价格步长。"""
        normalized = decimal_value(price, "price")
        require_positive(normalized, "price")
        if normalized % self.price_tick_size != 0:
            raise ValueError("price 不符合价格步长")

    def validate_notional(self, quantity: Decimal, price: Decimal) -> None:
        """验证名义金额满足交易所最小要求。"""
        notional = decimal_value(quantity, "quantity") * decimal_value(price, "price")
        if notional < self.min_notional:
            raise ValueError("名义金额小于最小下单金额")
