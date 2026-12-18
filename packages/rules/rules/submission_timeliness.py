"""规则：报销时效（submission_timeliness）。

依据制度：费用发生后 90 天内报销；年度费用最迟次年 1 月 10 日。
时限为 0 时关闭校验（测试与历史数据可关闭）。
"""

from __future__ import annotations

from datetime import date

from ..engine import Rule, RuleContext, RuleResult, Severity, parse_date


class SubmissionTimeliness(Rule):
    name = "submission_timeliness"
    description = "检查费用发生后是否在制度时限内提交报销"

    async def evaluate(self, ctx: RuleContext) -> RuleResult:
        limit_days = int(ctx.submission_limit_days or 0)
        if limit_days <= 0:
            return self.skipped("报销时限校验已关闭")

        invoice = ctx.field_doc("invoice")
        expense_date = parse_date(
            invoice.get("date") or ctx.fields.get("date") or ctx.fields.get("transaction_time")
        )
        if expense_date is None:
            return self.skipped("缺少费用发生日期，无法判断报销时效")

        today = ctx.today
        if expense_date > today:
            return self.skipped(f"费用发生日期 {expense_date} 晚于当前日期，跳过时效校验")

        elapsed = (today - expense_date).days
        if elapsed > limit_days:
            return self.failed(
                f"费用发生已 {elapsed} 天（{expense_date}），超过 {limit_days} 天报销时限",
                severity=Severity.HIGH,
                evidence_ids=ctx.evidence_of("date"),
                elapsed_days=elapsed,
                limit_days=limit_days,
                expense_date=str(expense_date),
            )

        annual_deadline = date(expense_date.year + 1, 1, 10)
        if expense_date.year < today.year and today > annual_deadline:
            return self.failed(
                f"{expense_date.year} 年度费用应在 {annual_deadline} 前报销，当前已逾期",
                severity=Severity.HIGH,
                evidence_ids=ctx.evidence_of("date"),
                annual_deadline=str(annual_deadline),
                expense_date=str(expense_date),
            )

        return self.passed(
            f"费用发生后 {elapsed} 天提交，未超 {limit_days} 天时限",
            evidence_ids=ctx.evidence_of("date"),
            elapsed_days=elapsed,
            limit_days=limit_days,
        )
