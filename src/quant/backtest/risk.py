"""从 JSON 配置加载的回测预交易风控。"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import date
from decimal import ROUND_FLOOR, Decimal
from enum import StrEnum
from pathlib import Path

from quant.core._validation import (
    decimal_value,
    quantize_decimal,
    require_non_negative,
    require_positive,
)
from quant.core.instruments import InstrumentSpec, MarketType
from quant.core.intents import MarketOrderIntent
from quant.core.orders import Fill, Order
from quant.core.portfolio import AccountSnapshot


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
    risk_per_trade_fraction: Decimal = Decimal("0.0025")
    max_concurrent_positions: int = 2
    max_leverage: Decimal = Decimal("3")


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
                    risk_per_trade_fraction=decimal_value(
                        limits.get("risk_per_trade_fraction", "0.0025"),
                        "risk_per_trade_fraction",
                    ),
                    max_concurrent_positions=int(limits.get("max_concurrent_positions", 2)),
                    max_leverage=decimal_value(limits.get("max_leverage", "3"), "max_leverage"),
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
        if self.pre_trade_limits.risk_per_trade_fraction <= 0:
            raise ValueError("risk_per_trade_fraction 必须为正")
        if self.pre_trade_limits.risk_per_trade_fraction > Decimal("1"):
            raise ValueError("risk_per_trade_fraction 不得超过 1")
        if self.pre_trade_limits.max_concurrent_positions <= 0:
            raise ValueError("max_concurrent_positions 必须为正整数")
        require_positive(self.pre_trade_limits.max_leverage, "max_leverage")


@dataclass(frozen=True, slots=True)
class RiskDecision:
    """风控审批结果，供订单更新和审计记录复用。"""

    status: RiskDecisionStatus
    reason: str | None = None
    approved_quantity: Decimal | None = None


class PreTradeRiskManager:
    """对实际可成交价格下的订单执行统一检查。"""

    def __init__(
        self,
        config: RiskConfig,
        instrument: InstrumentSpec | None,
        *,
        taker_fee_rate: Decimal = Decimal("0"),
        slippage_bps: Decimal = Decimal("0"),
    ) -> None:
        self._config = config
        self._instrument = instrument
        self._taker_fee_rate = decimal_value(taker_fee_rate, "taker_fee_rate")
        self._slippage_bps = decimal_value(slippage_bps, "slippage_bps")
        if config.pre_trade_limits.enforce_instrument_rules and instrument is None:
            raise ValueError("enforce_instrument_rules=true 时必须提供 InstrumentSpec")
        self._risk_day: date | None = None
        self._day_start_equity: Decimal | None = None
        self._high_watermark: Decimal | None = None

    def allow_new_entries(self, account: AccountSnapshot) -> RiskDecision:
        """检查运行时日损失/回撤闸门；退出订单不受此闸门影响。"""
        current = account.equity
        day = account.timestamp.date()
        if self._risk_day != day:
            self._risk_day = day
            self._day_start_equity = current
        if self._high_watermark is None or current > self._high_watermark:
            self._high_watermark = current
        if self._day_start_equity and current < self._day_start_equity * (
            Decimal("1") - self._config.runtime_limits.max_daily_loss_fraction
        ):
            return RiskDecision(RiskDecisionStatus.REJECTED, "daily_loss_limit")
        if self._high_watermark and current < self._high_watermark * (
            Decimal("1") - self._config.runtime_limits.max_drawdown_fraction
        ):
            return RiskDecision(RiskDecisionStatus.REJECTED, "drawdown_confirmation_required")
        return RiskDecision(RiskDecisionStatus.APPROVED)

    def size_entry(
        self, intent: MarketOrderIntent, *, reference_price: Decimal, account: AccountSnapshot
    ) -> RiskDecision:
        """按止损距离将入场意图换算为受限数量。"""
        if intent.position_effect.value != "open":
            return RiskDecision(RiskDecisionStatus.APPROVED, approved_quantity=intent.quantity)
        if intent.stop_loss_pct is None or intent.stop_loss_pct <= 0:
            return RiskDecision(RiskDecisionStatus.REJECTED, "invalid_stop_distance")
        price = decimal_value(reference_price, "reference_price")
        require_positive(price, "reference_price")
        risk_budget = account.equity * self._config.pre_trade_limits.risk_per_trade_fraction
        per_unit_risk = price * intent.stop_loss_pct
        cost = price * (self._taker_fee_rate * Decimal("2") + self._slippage_bps / Decimal("5000"))
        raw_quantity = risk_budget / (per_unit_risk + cost)
        if self._instrument is not None:
            step = self._instrument.quantity_step
            quantity = (raw_quantity / step).to_integral_value(rounding=ROUND_FLOOR) * step
            quantity = quantize_decimal(quantity)
            if quantity < self._instrument.min_quantity:
                return RiskDecision(RiskDecisionStatus.REJECTED, "quantity_below_minimum")
            try:
                self._instrument.validate_notional(quantity, price)
            except ValueError:
                return RiskDecision(RiskDecisionStatus.REJECTED, "min_notional")
        else:
            quantity = quantize_decimal(raw_quantity)
        if (
            self._config.pre_trade_limits.max_order_notional is not None
            and quantity * price > self._config.pre_trade_limits.max_order_notional
        ):
            return RiskDecision(RiskDecisionStatus.REJECTED, "max_order_notional")
        if account.available_margin < price * quantity / self._config.pre_trade_limits.max_leverage:
            return RiskDecision(RiskDecisionStatus.REJECTED, "insufficient_margin")
        limits = self._config.pre_trade_limits
        open_positions = sum(1 for position in account.positions.values() if position.quantity != 0)
        if (
            open_positions >= limits.max_concurrent_positions
            and intent.symbol not in account.positions
        ):
            return RiskDecision(RiskDecisionStatus.REJECTED, "max_concurrent_positions")
        existing_exposure = account.notional_exposure
        if existing_exposure <= 0:
            existing_exposure = sum(
                (abs(position.quantity) * price for position in account.positions.values()),
                Decimal("0"),
            )
        if (
            account.equity > 0
            and existing_exposure + quantity * price
            > account.equity * limits.max_total_exposure_fraction
        ):
            return RiskDecision(RiskDecisionStatus.REJECTED, "max_total_exposure_fraction")
        if account.equity > 0 and quantity * price > account.equity * limits.max_position_fraction:
            return RiskDecision(RiskDecisionStatus.REJECTED, "max_position_fraction")
        return RiskDecision(RiskDecisionStatus.APPROVED, approved_quantity=quantity)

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
