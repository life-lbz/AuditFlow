"""金额规范化与十进制计算工具。

规则与 ERP 比对必须避免二进制浮点误差，这里统一把金额解析为 Decimal，
对外再以固定两位小数的字符串保存，保证「原始文本 / 规范化值」可区分。
"""

from __future__ import annotations

from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

_CENT = Decimal("0.01")


def to_decimal(value: object) -> Decimal | None:
    """把常见金额写法解析为 Decimal；非法输入返回 None。"""
    if value is None:
        return None
    if isinstance(value, Decimal):
        return value
    text = str(value).strip()
    if not text:
        return None
    for token in ("¥", "￥", "CNY", "RMB", "元", ",", " "):
        text = text.replace(token, "")
    try:
        amount = Decimal(text)
    except (InvalidOperation, ValueError):
        return None
    if not amount.is_finite():
        return None
    return amount


def normalize_amount(value: object) -> str | None:
    """按「分」四舍五入为两位小数字符串；非法输入返回 None。"""
    amount = to_decimal(value)
    if amount is None:
        return None
    return str(amount.quantize(_CENT, rounding=ROUND_HALF_UP))


def normalize_amount_float(value: object) -> float | None:
    """规范化金额并转为 float，供现有规则引擎直接比较。"""
    text = normalize_amount(value)
    return float(text) if text is not None else None
