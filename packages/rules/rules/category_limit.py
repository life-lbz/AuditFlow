"""规则：报销类型额度校验（category_limit）。

额度来源为制度条款解析结果（rules/limits.py），不依赖模型算数。
- travel         ：住宿每晚（按职级与城市分档）、住宿单次上限、每日合计、伙食补贴、市内交通
- meal           ：工作餐、加班餐、业务招待分场景人均额度与单次上限
- office_supplies：单件额度；超过固定资产门槛时提示走固定资产流程

人数、晚数缺失时不再按 1 人 / 1 晚硬算，改为跳过并提示人工确认，避免误判。
"""

from __future__ import annotations

from ..engine import Rule, RuleContext, RuleResult, Severity, as_float, parse_date

# 判定为固定资产的说明关键词
_FIXED_ASSET_KEYWORDS = ("固定资产", "设备", "电脑", "笔记本", "显示器", "打印机", "家具", "空调")


class CategoryLimit(Rule):
    name = "category_limit"
    version = "2.0"
    description = "按报销类型、职级与制度额度校验是否超限"

    async def evaluate(self, ctx: RuleContext) -> RuleResult:
        invoice = ctx.field_doc("invoice")
        amount = as_float(invoice.get("amount")) or as_float(ctx.fields.get("amount")) or float(ctx.amount or 0)
        evidence = ctx.evidence_of("amount") + [e.evidence_id for e in ctx.policy_evidence]

        if ctx.category == "travel":
            return self._check_travel(ctx, amount, evidence)
        if ctx.category == "meal":
            return self._check_meal(ctx, amount, evidence)
        if ctx.category == "office_supplies":
            return self._check_office(ctx, amount, evidence)
        return self.skipped(f"未知报销类型 {ctx.category}，跳过额度校验", amount=amount)

    # ------------------------------------------------------------------
    def _hotel_nightly(self, ctx: RuleContext) -> float | None:
        """按职级与城市档位取住宿每晚上限；缺分档配置时回退通用额度。"""
        limits = ctx.policy_limits
        level = (ctx.employee_level or "employee").lower()
        tier1 = (ctx.city_tier or "other").lower() == "tier1"
        if level in {"vp", "exec", "chairman"}:
            return limits.get("hotel_cap_vp") or limits.get("hotel_nightly")
        if level == "director":
            return limits.get("hotel_cap_director") or limits.get("hotel_nightly")
        if level == "manager" and tier1:
            return limits.get("hotel_cap_manager_tier1") or limits.get("hotel_nightly")
        return limits.get("hotel_nightly")

    def _trip_days(self, ctx: RuleContext) -> float | None:
        start = parse_date(ctx.fields.get("trip_start"))
        end = parse_date(ctx.fields.get("trip_end"))
        if not start or not end:
            return None
        days = (end - start).days + 1
        return float(days) if days > 0 else None

    def _check_travel(self, ctx: RuleContext, amount: float, evidence: list[str]) -> RuleResult:
        nightly = self._hotel_nightly(ctx)
        cap = ctx.policy_limits.get("category_cap")
        single_cap = ctx.policy_limits.get("hotel_single_cap")
        daily_cap = ctx.policy_limits.get("travel_daily")
        subsidy_cap = ctx.policy_limits.get("travel_subsidy_daily")
        transport_cap = ctx.policy_limits.get("local_transport_daily")
        nights = as_float(ctx.field_doc("invoice").get("nights") or ctx.fields.get("nights"))
        days = self._trip_days(ctx)

        if nightly is None and cap is None and daily_cap is None:
            return self.skipped("未检索到差旅额度条款，无法判断是否超限", amount=amount)

        # 1) 住宿每晚额度
        if nightly is not None:
            effective_nights = nights
            if not effective_nights and days:
                effective_nights = max(1.0, days - 1)
            if not effective_nights:
                if amount > nightly + 1e-6 and not cap:
                    return self.skipped(
                        "缺少住宿晚数，无法判断是否超出每晚额度，请人工确认",
                        amount=amount,
                        limit=nightly,
                    )
            else:
                per_night = amount / effective_nights
                if per_night > nightly + 1e-6:
                    return self.failed(
                        f"住宿费用超出制度额度：每晚 {per_night:.2f} 元 > 上限 {nightly:.2f} 元"
                        f"（总额 {amount:.2f} 元 / {effective_nights:g} 晚）",
                        severity=Severity.MEDIUM,
                        evidence_ids=evidence,
                        per_night=round(per_night, 2),
                        limit=nightly,
                        nights=effective_nights,
                    )

        # 2) 住宿单次上限
        if single_cap is not None and amount > single_cap + 1e-6:
            return self.failed(
                f"住宿费单次 {amount:.2f} 元超出制度上限 {single_cap:.2f} 元",
                severity=Severity.MEDIUM,
                evidence_ids=evidence,
                amount=amount,
                limit=single_cap,
            )

        # 3) 差旅总额上限
        if cap is not None and amount > cap + 1e-6:
            return self.failed(
                f"差旅住宿总额 {amount:.2f} 元超出单次上限 {cap:.2f} 元",
                severity=Severity.MEDIUM,
                evidence_ids=evidence,
                amount=amount,
                limit=cap,
            )

        # 4) 每日合计控制线
        if daily_cap is not None and days:
            per_day = amount / days
            if per_day > daily_cap + 1e-6:
                return self.failed(
                    f"差旅每日合计 {per_day:.2f} 元超出制度控制线 {daily_cap:.2f} 元"
                    f"（总额 {amount:.2f} 元 / {days:g} 天）",
                    severity=Severity.MEDIUM,
                    evidence_ids=evidence,
                    per_day=round(per_day, 2),
                    limit=daily_cap,
                    days=days,
                )

        # 5) 伙食补贴与市内交通（有明细字段时校验，无明细不阻断）
        subsidy = as_float(ctx.fields.get("subsidy") or ctx.fields.get("meal_allowance"))
        if subsidy is not None and subsidy_cap is not None and days:
            if subsidy > subsidy_cap * days + 1e-6:
                return self.failed(
                    f"伙食补助 {subsidy:.2f} 元超出制度标准 {subsidy_cap:.2f} 元/天 × {days:g} 天",
                    severity=Severity.MEDIUM,
                    evidence_ids=evidence,
                    subsidy=subsidy,
                    limit=subsidy_cap,
                )
        transport = as_float(ctx.fields.get("local_transport"))
        if transport is not None and transport_cap is not None and days:
            if transport > transport_cap * days + 1e-6:
                return self.failed(
                    f"市内交通 {transport:.2f} 元超出制度标准 {transport_cap:.2f} 元/天 × {days:g} 天",
                    severity=Severity.MEDIUM,
                    evidence_ids=evidence,
                    transport=transport,
                    limit=transport_cap,
                )

        return self.passed(
            "住宿与差旅费用未超制度额度",
            evidence_ids=evidence,
            amount=amount,
            nightly_limit=nightly,
            nights=nights,
            days=days,
            daily_limit=daily_cap,
        )

    def _meal_limit(self, ctx: RuleContext) -> tuple[float | None, str]:
        """按事由识别工作餐 / 加班餐 / 业务招待，返回人均额度与场景名。"""
        text = f"{ctx.description} {ctx.fields.get('reason') or ''}".lower()
        limits = ctx.policy_limits
        if "招待" in text or "接待" in text:
            tier1 = (ctx.city_tier or "other").lower() == "tier1"
            limit = limits.get(
                "entertainment_per_person_tier1" if tier1 else "entertainment_per_person_other"
            )
            return limit, "业务招待"
        if "加班" in text:
            return limits.get("meal_overtime_per_person") or limits.get("meal_per_person"), "加班餐"
        return limits.get("meal_per_person"), "工作餐"

    def _check_meal(self, ctx: RuleContext, amount: float, evidence: list[str]) -> RuleResult:
        per_person, scene = self._meal_limit(ctx)
        if per_person is None:
            return self.skipped("未检索到餐饮额度条款，无法判断是否超限", amount=amount)

        attendees = as_float(ctx.field_doc("invoice").get("attendees") or ctx.fields.get("attendees"))
        if not attendees:
            if amount <= per_person + 1e-6:
                return self.passed(
                    f"{scene}金额未超制度额度（按 1 人计也不超）",
                    evidence_ids=evidence,
                    amount=amount,
                    limit=per_person,
                    scene=scene,
                )
            return self.skipped(
                f"缺少用餐人数，无法判断{scene}人均是否超限，请人工确认",
                amount=amount,
                limit=per_person,
                scene=scene,
            )

        avg = amount / max(1.0, attendees)
        if avg > per_person + 1e-6:
            return self.failed(
                f"餐饮人均费用 {avg:.2f} 元超出制度上限 {per_person:.2f} 元"
                f"（{scene}，总额 {amount:.2f} 元 / {attendees:g} 人）",
                severity=Severity.MEDIUM,
                evidence_ids=evidence,
                per_person=round(avg, 2),
                limit=per_person,
                attendees=attendees,
                scene=scene,
            )

        # 业务招待另受单次总额限制
        if scene == "业务招待":
            single_cap = ctx.policy_limits.get("entertainment_single_cap")
            if single_cap is not None and amount > single_cap + 1e-6:
                return self.failed(
                    f"单次业务招待 {amount:.2f} 元超出制度上限 {single_cap:.2f} 元",
                    severity=Severity.HIGH,
                    evidence_ids=evidence,
                    amount=amount,
                    limit=single_cap,
                )

        return self.passed(
            f"餐饮人均费用未超制度额度（{scene}）",
            evidence_ids=evidence,
            per_person=round(avg, 2),
            limit=per_person,
            scene=scene,
        )

    def _check_office(self, ctx: RuleContext, amount: float, evidence: list[str]) -> RuleResult:
        single = ctx.policy_limits.get("office_single_item")
        threshold = ctx.policy_limits.get("fixed_asset_threshold")
        text = f"{ctx.description} {ctx.fields.get('reason') or ''}"

        # 超过固定资产门槛且说明含资产类关键词：应走固定资产流程，不适用本规定
        if threshold is not None and amount > threshold + 1e-6 and any(k in text for k in _FIXED_ASSET_KEYWORDS):
            return self.failed(
                f"单件 {amount:.2f} 元且属固定资产范畴（门槛 {threshold:.2f} 元），应走固定资产采购流程",
                severity=Severity.HIGH,
                evidence_ids=evidence,
                amount=amount,
                threshold=threshold,
            )

        if single is None:
            return self.skipped("未检索到办公用品额度条款，无法判断是否超限", amount=amount)
        if amount > single + 1e-6:
            return self.failed(
                f"办公用品单件金额 {amount:.2f} 元超出制度上限 {single:.2f} 元",
                severity=Severity.MEDIUM,
                evidence_ids=evidence,
                amount=amount,
                limit=single,
            )
        return self.passed("办公用品单件金额未超制度额度", evidence_ids=evidence, amount=amount, limit=single)
