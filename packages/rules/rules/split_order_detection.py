"""规则：拆单识别（split_order_detection）。

依据制度：禁止化整为零规避审批权限。
判定：同一员工、同一供应商，在窗口期内多笔均低于审批阈值，但合计超过阈值。
"""

from __future__ import annotations

from ..engine import Rule, RuleContext, RuleResult, Severity, as_float, parse_date

_DEFAULT_THRESHOLD = 5000.0


class SplitOrderDetection(Rule):
    name = "split_order_detection"
    description = "识别同一员工对同一供应商拆分多笔规避审批阈值的行为"

    async def evaluate(self, ctx: RuleContext) -> RuleResult:
        invoice = ctx.field_doc("invoice")
        amount = as_float(invoice.get("amount")) or as_float(ctx.fields.get("amount")) or float(ctx.amount or 0)
        vendor = str(invoice.get("vendor") or ctx.fields.get("vendor") or "").strip()
        expense_date = parse_date(invoice.get("date") or ctx.fields.get("date"))
        threshold = float(ctx.policy_limits.get("approval_threshold") or _DEFAULT_THRESHOLD)
        window = int(ctx.split_window_days or 30)

        if amount >= threshold:
            return self.skipped(
                f"单笔金额 {amount:.2f} 元已达审批阈值 {threshold:.2f} 元，不适用拆单判断",
                amount=amount,
                threshold=threshold,
            )
        if not vendor or expense_date is None:
            return self.skipped("缺少供应商或费用日期，无法做拆单判断")

        related: list[dict] = []
        total = amount
        for past in ctx.history:
            if past.get("case_id") == ctx.case_id:
                continue
            if ctx.employee_id and str(past.get("employee_id") or "") != str(ctx.employee_id):
                continue
            if str(past.get("vendor") or "").strip() != vendor:
                continue
            past_date = parse_date(past.get("date"))
            past_amount = as_float(past.get("amount"))
            if past_date is None or past_amount is None:
                continue
            if abs((expense_date - past_date).days) > window:
                continue
            if past_amount >= threshold:
                continue
            related.append({"case_id": past.get("case_id"), "amount": past_amount, "date": str(past_date)})
            total += past_amount

        if related and total > threshold + 1e-6:
            return self.failed(
                f"疑似拆单规避审批：{window} 天内向供应商「{vendor}」报销 "
                f"{len(related) + 1} 笔，合计 {total:.2f} 元超过审批阈值 {threshold:.2f} 元",
                severity=Severity.HIGH,
                evidence_ids=ctx.evidence_of("vendor") + ctx.evidence_of("amount"),
                related_cases=[item["case_id"] for item in related],
                total_amount=round(total, 2),
                threshold=threshold,
                window_days=window,
            )

        return self.passed(
            f"{window} 天内同供应商合计 {total:.2f} 元，未触发拆单判断",
            checked_history=len(ctx.history),
            total_amount=round(total, 2),
            threshold=threshold,
        )
