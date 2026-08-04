"""核心领域模型共用的值与时间校验。"""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

DECIMAL_PLACES = 6
DECIMAL_QUANTUM = Decimal("0.000001")


def decimal_value(value: Decimal | int | float | str, field_name: str) -> Decimal:
    """转换为 Decimal，避免从二进制浮点直接继承误差。"""
    try:
        converted = Decimal(str(value))
    except (InvalidOperation, ValueError) as error:
        raise ValueError(f"{field_name} 必须是有效数值") from error
    if not converted.is_finite():
        raise ValueError(f"{field_name} 必须是有限数值")
    return quantize_decimal(converted)


def quantize_decimal(value: Decimal | int | float | str) -> Decimal:
    """按项目统一规则保留六位小数，使用四舍五入。"""
    try:
        converted = Decimal(str(value))
    except (InvalidOperation, ValueError) as error:
        raise ValueError("数值必须是有效 Decimal") from error
    if not converted.is_finite():
        raise ValueError("数值必须是有限 Decimal")
    return converted.quantize(DECIMAL_QUANTUM, rounding=ROUND_HALF_UP)


def require_positive(value: Decimal, field_name: str) -> None:
    """要求严格正数。"""
    if value <= 0:
        raise ValueError(f"{field_name} 必须大于 0")


def require_non_negative(value: Decimal, field_name: str) -> None:
    """要求非负数。"""
    if value < 0:
        raise ValueError(f"{field_name} 不得小于 0")


def require_utc(timestamp: datetime, field_name: str) -> None:
    """要求带时区且其 UTC 偏移为零。"""
    if timestamp.tzinfo is None or timestamp.utcoffset() != UTC.utcoffset(timestamp):
        raise ValueError(f"{field_name} 必须是带 UTC 时区的时间")


def require_non_blank(value: str, field_name: str) -> None:
    """要求非空文本。"""
    if not value.strip():
        raise ValueError(f"{field_name} 不得为空")
