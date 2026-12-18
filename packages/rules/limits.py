"""从制度文本中提取结构化额度（金额与额度必须由代码计算）。

制度文本由 data 生成器以固定表述产出，这里用确定性正则解析，
避免把额度判断交给模型（模型只负责检索命中，不负责算数）。
"""

from __future__ import annotations

import re
from typing import Any

_NUM = r"([0-9][0-9,]*(?:\.[0-9]+)?)"

_PATTERNS: dict[str, tuple[re.Pattern[str], ...]] = {
    "hotel_nightly": (
        re.compile(rf"住宿[^。；\n]{{0,20}}?每晚(?:上限|不超过|不得超过|标准为)\s*{_NUM}\s*元"),
        re.compile(rf"酒店[^。；\n]{{0,20}}?每晚(?:上限|不超过|不得超过|标准为)\s*{_NUM}\s*元"),
    ),
    "meal_per_person": (
        re.compile(rf"(?:餐饮|用餐|伙食)[^。；\n]{{0,20}}?人均(?:上限|不超过|不得超过|标准为)\s*{_NUM}\s*元"),
        re.compile(rf"人均(?:上限|不超过|不得超过|标准为)\s*{_NUM}\s*元"),
    ),
    "office_single_item": (
        re.compile(rf"(?:办公用品)?[^。；\n]{{0,20}}?单件(?:上限|不超过|不得超过|标准为)\s*{_NUM}\s*元"),
    ),
    "travel_daily": (
        re.compile(rf"(?:差旅|出差)[^。；\n]{{0,20}}?每日(?:上限|不超过|不得超过|标准为)\s*{_NUM}\s*元"),
        re.compile(rf"每日(?:上限|不超过|不得超过|标准为)\s*{_NUM}\s*元"),
    ),
    "approval_threshold": (
        re.compile(rf"(?:单笔|单次|金额)[^。；\n]{{0,18}}?(?:超过|达到|大于|满)\s*{_NUM}\s*元[^。；\n]{{0,12}}?审批"),
        re.compile(rf"(?:超过|达到|大于|满)\s*{_NUM}\s*元[^。；\n]{{0,12}}?(?:需|须|应当)[^。；\n]{{0,8}}?审批"),
    ),
    # 补贴与市内交通按自然日控制
    "travel_subsidy_daily": (
        re.compile(rf"伙食补助[^。；\n]{{0,40}}?每人每天\s*{_NUM}\s*元"),
    ),
    "local_transport_daily": (
        re.compile(rf"市内交通费每日(?:限额|上限|不超过)\s*{_NUM}\s*元"),
    ),
    # 餐费分场景：加班餐与业务招待
    "meal_overtime_per_person": (
        re.compile(rf"加班餐[^。；\n]{{0,24}}?人均(?:标准|上限|不超过)\s*{_NUM}\s*元"),
    ),
    "entertainment_per_person_tier1": (
        re.compile(rf"餐饮接待标准[^。；\n]{{0,20}}?每人\s*{_NUM}\s*元以内"),
        re.compile(rf"接待[^。；\n]{{0,16}}?一线城市[^。；\n]{{0,10}}?每人\s*{_NUM}\s*元"),
    ),
    "entertainment_per_person_other": (
        re.compile(rf"其他城市[^。；\n]{{0,10}}?每人\s*{_NUM}\s*元以内"),
    ),
    "entertainment_single_cap": (
        re.compile(rf"单次招待费用(?:不超过|上限)\s*{_NUM}\s*元"),
    ),
    # 职级住宿分档
    "hotel_cap_manager_tier1": (
        re.compile(rf"经理在一线城市每晚上限\s*{_NUM}\s*元"),
    ),
    "hotel_cap_director": (
        re.compile(rf"总监\s*{_NUM}\s*元"),
    ),
    "hotel_cap_vp": (
        re.compile(rf"副总及以上\s*{_NUM}\s*元"),
    ),
    "hotel_single_cap": (
        re.compile(rf"差旅住宿单次报销上限\s*{_NUM}\s*元"),
    ),
    "fixed_asset_threshold": (
        re.compile(rf"单价\s*{_NUM}\s*元以上[^。；\n]{{0,16}}?固定资产"),
    ),
}

# 制度默认值：检索未命中条款时兜底使用，保证规则始终有可比较的额度
DEFAULT_LIMITS: dict[str, float] = {
    "hotel_nightly": 500.0,
    "meal_per_person": 100.0,
    "meal_overtime_per_person": 60.0,
    "entertainment_per_person_tier1": 300.0,
    "entertainment_per_person_other": 200.0,
    "entertainment_single_cap": 5000.0,
    "office_single_item": 2000.0,
    "fixed_asset_threshold": 2000.0,
    "travel_daily": 1200.0,
    "travel_subsidy_daily": 100.0,
    "local_transport_daily": 100.0,
    "hotel_cap_manager_tier1": 650.0,
    "hotel_cap_director": 800.0,
    "hotel_cap_vp": 1000.0,
    "hotel_single_cap": 8000.0,
}

_CATEGORY_CAP_PATTERNS = (
    re.compile(rf"差旅[^。；\n]{{0,20}}?(?:单次|每次)?(?:上限|不超过|不得超过|总计不超过)\s*{_NUM}\s*元"),
    re.compile(rf"餐饮[^。；\n]{{0,20}}?(?:单次|每次)?(?:上限|不超过|不得超过|总计不超过)\s*{_NUM}\s*元"),
    re.compile(rf"办公用品[^。；\n]{{0,20}}?(?:单次|每次)?(?:上限|不超过|不得超过|总计不超过)\s*{_NUM}\s*元"),
)


def _num(raw: str) -> float:
    return float(raw.replace(",", ""))


def extract_limits(chunks: list[dict[str, Any]]) -> dict[str, float]:
    """从检索到的制度片段中提取额度。

    chunks 元素需包含 content（原文），可含 category。后命中的值覆盖先命中的值，
    以「更具体、更靠后的条款」为准（制度通常把特殊规定写在后面）。
    """
    limits: dict[str, float] = {}
    for chunk in chunks:
        content = str(chunk.get("content") or "")
        for key, patterns in _PATTERNS.items():
            for pattern in patterns:
                m = pattern.search(content)
                if m:
                    limits[key] = _num(m.group(1))
                    break
    return limits


def resolve_limits(chunks: list[dict[str, Any]]) -> dict[str, float]:
    """制度默认额度 + 检索命中覆盖，保证规则始终有可比较的额度。"""
    limits = dict(DEFAULT_LIMITS)
    limits.update(extract_limits(chunks))
    return limits


def extract_category_cap(chunks: list[dict[str, Any]], category: str) -> float | None:
    """提取指定报销类型的总额上限。

    优先采用含「单次/每次」的明确上限表述，避免与「每日上限」等日限额混淆。
    """
    label = {"travel": "差旅", "meal": "餐饮", "office_supplies": "办公用品"}.get(category)
    if not label:
        return None

    specific: float | None = None
    fallback: float | None = None
    for chunk in chunks:
        content = str(chunk.get("content") or "")
        if label not in content:
            continue
        for pattern in _CATEGORY_CAP_PATTERNS:
            for m in pattern.finditer(content):
                text = m.group(0)
                if label not in text:
                    continue
                value = _num(m.group(1))
                if "单次" in text or "每次" in text:
                    specific = value
                else:
                    fallback = value
    return specific if specific is not None else fallback
