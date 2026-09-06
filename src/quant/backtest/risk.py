"""从 JSON 配置加载的回测预交易风控。"""

from __future__ import annotations

import json
from dataclasses import dataclass
from decimal import Decimal
from enum import StrEnum
from pathlib import Path

from quant.core._validation import decimal_value, require_non_negative
from quant.core.instruments import InstrumentSpec, MarketType
from quant.core.orders import Fill, Order


class RiskDecisionStatus(StrEnum):
    """预交易风控结论。"""

    APPROVED = "approved"
    REJECTED = "rejected"


@dataclass(frozen=True, slots=True)
class MarketRiskConfig:
    """市场和账户的基础限制。"""

    market_type: MarketType
    quote_currency: str
    cash_only: bool
    allow_short: bool


@dataclass(frozen=True, slots=True)
class PreTradeRiskLimits:
    """下单前可检查的风险阈值。"""

    max_order_notional: Decimal | None
    max_position_fraction: Decimal
    max_total_exposure_fraction: Decimal
    enforce_instrument_rules: bool


@dataclass(frozen=True, slots=True)
class RuntimeRiskLimits:
    """未来运行时熔断的参数；Phase 2 仅加载和记录。"""

    max_daily_loss_fraction: Decimal
    max_drawdown_fraction: Decimal


@dataclass(frozen=True, slots=True)
class RiskConfig:
    """风险 JSON 的强类型表示。"""

    schema_version: int
    market: MarketRiskConfig
    pre_trade_limits: PreTradeRiskLimits
    runtime_limits: RuntimeRiskLimits

    @classmethod
    def from_json(cls, path: Path) -> RiskConfig:
        """读取并校验项目风险 JSON。"""
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as error:
            raise ValueError(f"无法读取风险配置：{path}") from error
        if payload.get("schema_version") != 1:
            raise ValueError("仅支持风险配置 schema_version=1")
        market = payload.get("market", {})
        limits = payload.get("pre_trade_limits", {})
        runtime = payload.get("runtime_limits", {})
        try:
            max_order_value = limits["max_order_notional"]
            max_order_notional = None
            if max_order_value is not None:
                max_order_notional = decimal_value(max_order_value, "max_order_notional")
            config = cls(
                schema_version=1,
                market=MarketRiskConfig(
                    market_type=MarketType(market["market_type"]),
                    quote_currency=str(market["quote_currency"]),
                    cash_only=bool(market["cash_only"]),
                    allow_short=bool(market["allow_short"]),
                ),
                pre_trade_limits=PreTradeRiskLimits(
                    max_order_notional=max_order_notional,
                    max_position_fraction=decimal_value(
                        limits["max_position_fraction"], "max_position_fraction"
                    ),
                    max_total_exposure_fraction=decimal_value(
                        limits["max_total_exposure_fraction"], "max_total_exposure_fraction"
                    ),
                    enforce_instrument_rules=bool(limits["enforce_instrument_rules"]),
                ),
                runtime_limits=RuntimeRiskLimits(
                    max_daily_loss_fraction=decimal_value(
                        runtime["max_daily_loss_fraction"], "max_daily_loss_fraction"
                    ),
                    max_drawdown_fraction=decimal_value(
                        runtime["max_drawdown_fraction"], "max_drawdown_fraction"
                    ),
                ),
            )
        except (KeyError, TypeError, ValueError) as error:
            raise ValueError("风险配置字段缺失或无效") from error
        config._validate()
        return config

    def _validate(self) -> None:
        for field_name in ("max_position_fraction", "max_total_exposure_fraction"):
            value = getattr(self.pre_trade_limits, field_name)
            if value <= 0 or value > Decimal("1"):
                raise ValueError(f"{field_name} 必须在 (0, 1] 范围内")
        for field_name in ("max_daily_loss_fraction", "max_drawdown_fraction"):
            value = getattr(self.runtime_limits, field_name)
            if value <= 0 or value > Decimal("1"):
                raise ValueError(f"{field_name} 必须在 (0, 1] 范围内")
        if self.pre_trade_limits.max_order_notional is not None:
            require_non_negative(self.pre_trade_limits.max_order_notional, "max_order_notional")
        if self.market.market_type != MarketType.SPOT or not self.market.cash_only:
            raise ValueError("Phase 2 仅支持 spot cash-only 风险配置")
        if self.market.allow_short:
            raise ValueError("Phase 2 不支持 allow_short=true")


@dataclass(frozen=True, slots=True)
class RiskDecision:
    """风控审批结果，供订单更新和审计记录复用。"""

    status: RiskDecisionStatus
    reason: str | None = None


class PreTradeRiskManager:
    """对实际可成交价格下的订单执行统一检查。"""

    def __init__(self, config: RiskConfig, instrument: InstrumentSpec | None) -> None:
        self._config = config
        self._instrument = instrument
        if config.pre_trade_limits.enforce_instrument_rules and instrument is None:
            raise ValueError("enforce_instrument_rules=true 时必须提供 InstrumentSpec")

    def assess(
        self,
        order: Order,
        fill: Fill,
        *,
        cash: Decimal,
        current_quantity: Decimal,
        current_equity: Decimal,
    ) -> RiskDecision:
        """在成交前审查订单、成本和现货头寸限制。"""
        notional = fill.quantity * fill.price
        limits = self._config.pre_trade_limits
        if limits.max_order_notional is not None and notional > limits.max_order_notional:
            return RiskDecision(RiskDecisionStatus.REJECTED, "max_order_notional")
        if self._instrument is not None:
            try:
                self._instrument.validate_quantity(fill.quantity)
                self._instrument.validate_price(fill.price)
                self._instrument.validate_notional(fill.quantity, fill.price)
            except ValueError as error:
                return RiskDecision(RiskDecisionStatus.REJECTED, f"instrument_rule:{error}")
        if self._instrument is not None and self._instrument.market_type is MarketType.PERPETUAL:
            if order.position_effect.value == "close":
                if current_quantity < fill.quantity:
                    return RiskDecision(RiskDecisionStatus.REJECTED, "insufficient_position")
                return RiskDecision(RiskDecisionStatus.APPROVED)
            total_cost = notional + fill.fee
            if cash < total_cost:
                return RiskDecision(RiskDecisionStatus.REJECTED, "insufficient_margin")
            if current_equity > 0 and fill.quantity * fill.price > (
                current_equity * limits.max_position_fraction
            ):
                return RiskDecision(RiskDecisionStatus.REJECTED, "max_position_fraction")
            return RiskDecision(RiskDecisionStatus.APPROVED)
        if order.side.value == "buy":
            total_cost = notional + fill.fee
            if cash < total_cost:
                return RiskDecision(RiskDecisionStatus.REJECTED, "insufficient_cash")
            if current_equity > 0 and (current_quantity + fill.quantity) * fill.price > (
                current_equity * limits.max_position_fraction
            ):
                return RiskDecision(RiskDecisionStatus.REJECTED, "max_position_fraction")
            return RiskDecision(RiskDecisionStatus.APPROVED)
        if current_quantity < fill.quantity:
            return RiskDecision(RiskDecisionStatus.REJECTED, "insufficient_position")
        return RiskDecision(RiskDecisionStatus.APPROVED)
