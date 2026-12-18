"""规则：发票必需字段完整性（invoice_required_fields）。"""

from __future__ import annotations

import re

from ..engine import Rule, RuleContext, RuleResult, Severity
from ..schema_fields import FIELD_LABELS, INVOICE_REQUIRED


class InvoiceRequiredFields(Rule):
    name = "invoice_required_fields"
    description = "检查发票是否包含发票号、金额、日期、供应商等必需字段"

    async def evaluate(self, ctx: RuleContext) -> RuleResult:
        if "invoice" not in ctx.document_types:
            return self.failed(
                "案件缺少发票文档，无法核验报销依据",
                severity=Severity.HIGH,
                has_invoice=False,
            )

        invoice_fields = ctx.field_doc("invoice")
        missing = [f for f in INVOICE_REQUIRED if not invoice_fields.get(f)]
        evidence = [e for f in INVOICE_REQUIRED for e in ctx.evidence_of(f)]

        if missing:
            labels = "、".join(FIELD_LABELS.get(f, f) for f in missing)
            return self.failed(
                f"发票缺少必需字段：{labels}",
                severity=Severity.HIGH,
                evidence_ids=evidence,
                missing_fields=missing,
                invoice_document_id=ctx.document_ids.get("invoice"),
            )

        # 抬头与税号内容校验：个人抬头、非法税号不得报销
        title = str(invoice_fields.get("title") or "").strip()
        if "个人" in title:
            return self.failed(
                "发票抬头为个人，不符合制度规定的公司抬头要求",
                severity=Severity.HIGH,
                evidence_ids=evidence,
                title=title,
            )
        tax_no = str(invoice_fields.get("tax_no") or "").strip()
        normalized_tax = re.sub(r"[^0-9A-Za-z]", "", tax_no).upper()
        if tax_no and len(normalized_tax) not in {15, 18, 20}:
            return self.failed(
                f"发票税号格式不正确（{tax_no}），应为 15/18/20 位统一社会信用代码",
                severity=Severity.HIGH,
                evidence_ids=evidence,
                tax_no=tax_no,
            )

        company = (ctx.company_title or "").strip()
        title_matches_company = bool(company) and (
            company in title or title in company
        )

        # 金额必须为正数且可解析
        from ..engine import as_float

        amount = as_float(invoice_fields.get("amount"))
        if amount is None or amount <= 0:
            return self.failed(
                "发票金额缺失或非法",
                severity=Severity.HIGH,
                evidence_ids=evidence,
                missing_fields=["amount"],
            )

        message = "发票必需字段完整"
        if company and title and not title_matches_company:
            message += f"；抬头「{title}」与公司全称「{company}」不一致，请人工确认"
        return self.passed(
            message,
            evidence_ids=evidence,
            fields={k: invoice_fields.get(k) for k in INVOICE_REQUIRED},
            amount=amount,
            title_matches_company=title_matches_company,
        )
