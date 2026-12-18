"""制度对齐新增规则的测试：报销时效、拆单、额度降级、抬头税号、事后审批与审批矩阵。"""

from __future__ import annotations

from datetime import date
from typing import Any

import pytest

from packages.approval.routing import resolve_steps
from packages.core.models import Case, Department, User
from packages.rules.engine import RuleContext, RuleStatus, Severity
from packages.rules.rules.approval_required import ApprovalRequired
from packages.rules.rules.category_limit import CategoryLimit
from packages.rules.rules.invoice_required_fields import InvoiceRequiredFields
from packages.rules.rules.split_order_detection import SplitOrderDetection
from packages.rules.rules.submission_timeliness import SubmissionTimeliness

FULL_INVOICE: dict[str, Any] = {
    "invoice_no": "INV-2026-100",
    "amount": 100.0,
    "date": "2026-10-05",
    "vendor": "中国铁路",
    "title": "星海科技有限公司",
    "tax_no": "91310000MA1FL0X23K",
}


def build_ctx(**overrides: Any) -> RuleContext:
    fields = {"amount": 100.0, "date": "2026-10-05"}
    base: dict[str, Any] = {
        "case_id": "case_inst_001",
        "employee_id": "emp_001",
        "category": "meal",
        "amount": 100.0,
        "fields": fields,
        "by_document": {"doc_inv": dict(FULL_INVOICE)},
        "document_types": ["invoice"],
        "document_ids": {"invoice": "doc_inv"},
    }
    base.update(overrides)
    return RuleContext(**base)


# ---------------------------------------------------------------------------
# 报销时效
# ---------------------------------------------------------------------------


async def test_submission_timeliness_overdue():
    ctx = build_ctx(
        today=date(2026, 12, 19),
        submission_limit_days=90,
        by_document={"doc_inv": {**FULL_INVOICE, "date": "2026-06-01"}},
        fields={"date": "2026-06-01", "amount": 100.0},
    )
    result = await SubmissionTimeliness().evaluate(ctx)
    assert result.status == RuleStatus.FAILED
    assert result.severity == Severity.HIGH
    assert result.result_json["elapsed_days"] > 90


async def test_submission_timeliness_disabled():
    ctx = build_ctx(submission_limit_days=0)
    result = await SubmissionTimeliness().evaluate(ctx)
    assert result.status == RuleStatus.SKIPPED


# ---------------------------------------------------------------------------
# 拆单识别
# ---------------------------------------------------------------------------


async def test_split_order_detection_flags_accumulation():
    ctx = build_ctx(
        category="office_supplies",
        amount=3000.0,
        by_document={"doc_inv": {**FULL_INVOICE, "amount": 3000.0, "vendor": "晨光文具", "date": "2026-10-10"}},
        fields={"amount": 3000.0, "vendor": "晨光文具", "date": "2026-10-10"},
        policy_limits={"approval_threshold": 5000.0},
        history=[
            {
                "case_id": "case_old",
                "employee_id": "emp_001",
                "vendor": "晨光文具",
                "amount": 3000.0,
                "date": "2026-10-05",
            }
        ],
    )
    result = await SplitOrderDetection().evaluate(ctx)
    assert result.status == RuleStatus.FAILED
    assert result.severity == Severity.HIGH
    assert result.result_json["total_amount"] == 6000.0


async def test_split_order_detection_ignores_other_vendor_or_employee():
    ctx = build_ctx(
        category="office_supplies",
        amount=3000.0,
        by_document={"doc_inv": {**FULL_INVOICE, "amount": 3000.0, "vendor": "晨光文具", "date": "2026-10-10"}},
        fields={"amount": 3000.0, "vendor": "晨光文具", "date": "2026-10-10"},
        policy_limits={"approval_threshold": 5000.0},
        history=[
            {"case_id": "case_a", "employee_id": "emp_001", "vendor": "其他公司", "amount": 3000.0, "date": "2026-10-05"},
            {"case_id": "case_b", "employee_id": "emp_999", "vendor": "晨光文具", "amount": 3000.0, "date": "2026-10-05"},
        ],
    )
    result = await SplitOrderDetection().evaluate(ctx)
    assert result.status == RuleStatus.PASSED


# ---------------------------------------------------------------------------
# 人数 / 晚数缺失时的降级
# ---------------------------------------------------------------------------


async def test_meal_without_attendees_skips_instead_of_failing():
    ctx = build_ctx(
        category="meal",
        amount=500.0,
        by_document={"doc_inv": {**FULL_INVOICE, "amount": 500.0}},
        fields={"amount": 500.0},
        policy_limits={"meal_per_person": 100.0},
    )
    result = await CategoryLimit().evaluate(ctx)
    assert result.status == RuleStatus.SKIPPED
    assert "用餐人数" in result.message


async def test_travel_without_nights_skips_instead_of_failing():
    ctx = build_ctx(
        category="travel",
        amount=3000.0,
        by_document={"doc_inv": {**FULL_INVOICE, "amount": 3000.0}},
        fields={"amount": 3000.0},
        policy_limits={"hotel_nightly": 500.0},
    )
    result = await CategoryLimit().evaluate(ctx)
    assert result.status == RuleStatus.SKIPPED
    assert "晚数" in result.message


# ---------------------------------------------------------------------------
# 发票抬头与税号
# ---------------------------------------------------------------------------


async def test_invoice_personal_title_fails():
    ctx = build_ctx(
        by_document={"doc_inv": {**FULL_INVOICE, "title": "张三（个人）"}},
        company_title="星海科技有限公司",
    )
    result = await InvoiceRequiredFields().evaluate(ctx)
    assert result.status == RuleStatus.FAILED
    assert result.severity == Severity.HIGH


async def test_invoice_invalid_tax_no_fails():
    ctx = build_ctx(by_document={"doc_inv": {**FULL_INVOICE, "tax_no": "123"}})
    result = await InvoiceRequiredFields().evaluate(ctx)
    assert result.status == RuleStatus.FAILED
    assert "税号" in result.message


async def test_invoice_title_mismatch_only_notes():
    ctx = build_ctx(
        by_document={"doc_inv": {**FULL_INVOICE, "title": "星海科技（上海）有限公司"}},
        company_title="星海科技有限公司",
    )
    result = await InvoiceRequiredFields().evaluate(ctx)
    assert result.status == RuleStatus.PASSED
    assert "不一致" in result.message


# ---------------------------------------------------------------------------
# 事前审批时间
# ---------------------------------------------------------------------------


async def test_approval_after_expense_fails():
    ctx = build_ctx(
        category="travel",
        amount=800.0,
        document_types=["invoice", "approval_email"],
        document_ids={"invoice": "doc_inv", "approval_email": "doc_mail"},
        by_document={
            "doc_inv": {**FULL_INVOICE, "amount": 800.0, "date": "2026-10-01"},
            "doc_mail": {"approval_result": "同意", "approved_at": "2026-10-12", "approver": "刘建国"},
        },
        fields={"amount": 800.0, "date": "2026-10-01"},
        policy_limits={"approval_threshold": 5000.0},
    )
    result = await ApprovalRequired().evaluate(ctx)
    assert result.status == RuleStatus.FAILED
    assert "事后审批" in result.message


# ---------------------------------------------------------------------------
# 审批矩阵
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_approval_matrix_adds_exec_and_chairman(session):
    session.add(Department(id="dept_rd", name="研发部", manager_id="mgr_1"))
    session.add_all(
        [
            User(id="emp_1", username="emp_1", role="employee", department_id="dept_rd", manager_id="mgr_1"),
            User(id="mgr_1", username="mgr_1", role="manager", department_id="dept_rd"),
            User(id="vp_1", username="vp_1", role="exec", department_id="dept_admin", level="vp"),
            User(id="gm_1", username="gm_1", role="chairman", department_id="dept_admin", level="vp"),
        ]
    )
    mid = Case(id="case_mid", employee_id="emp_1", category="travel", amount=20000.0)
    big = Case(id="case_big", employee_id="emp_1", category="travel", amount=80000.0)
    session.add_all([mid, big])
    await session.flush()

    mid_roles = [s.required_role for s in await resolve_steps(session, mid)]
    big_roles = [s.required_role for s in await resolve_steps(session, big)]
    assert mid_roles == ["manager", "reviewer", "exec"]
    assert big_roles == ["manager", "reviewer", "exec", "chairman"]


@pytest.mark.asyncio
async def test_exec_can_finalize_approval(session):
    """分管副总作为末级审批人时，状态机允许 WAITING_APPROVAL → EXECUTING。"""
    from packages.core.state_machine import CaseEvent, transition

    session.add(
        Case(
            id="case_guard_exec",
            employee_id="emp_1",
            category="travel",
            amount=20000.0,
            status="WAITING_APPROVAL",
            state_version=0,
        )
    )
    await session.commit()

    case = await transition(
        session,
        "case_guard_exec",
        CaseEvent.APPROVED,
        expected_version=0,
        actor="vp_1",
        context={"actor_role": "exec"},
    )
    assert case.status == "EXECUTING"
    assert case.state_version == 1


# ---------------------------------------------------------------------------
# 验证器：保守结论不应因「未引用证据」被判失败
# ---------------------------------------------------------------------------

def test_conservative_escalate_without_evidence_passes():
    from packages.verifier.deterministic import DeterministicContext, verify_deterministic

    ctx = DeterministicContext(
        decision={
            "decision": "escalate",
            "risk_level": "high",
            "confidence": 0.0,
            "summary": "模型服务不可用，转人工处理",
            "evidence_ids": [],
        }
    )
    assert verify_deterministic(ctx).status == "passed"


def test_approve_without_evidence_still_fails():
    from packages.verifier.deterministic import DeterministicContext, verify_deterministic

    ctx = DeterministicContext(
        decision={"decision": "approve", "risk_level": "low", "confidence": 0.9}
    )
    result = verify_deterministic(ctx)
    assert result.status == "failed"
    assert "evidence_coverage" in result.failed_checks


# ---------------------------------------------------------------------------
# 审批 SLA：超时升级不应把后续节点连带跳过
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_escalation_does_not_cascade_through_chain(session):
    from datetime import datetime, timedelta, timezone

    from packages.approval.routing import (
        current_step,
        ensure_steps,
        escalate_if_overdue,
    )

    session.add_all(
        [
            User(id="emp_sla", username="emp_sla", role="employee", department_id="dept_rd", manager_id="mgr_sla"),
            User(id="mgr_sla", username="mgr_sla", role="manager", department_id="dept_rd"),
        ]
    )
    case = Case(
        id="case_sla_cascade",
        employee_id="emp_sla",
        category="travel",
        amount=5000.0,
        status="WAITING_APPROVAL",
        state_version=0,
    )
    session.add(case)
    await session.flush()

    steps = await ensure_steps(session, case)
    overdue = datetime.now(timezone.utc) - timedelta(days=10)
    for step in steps:
        step.created_at = overdue
    await session.flush()

    await escalate_if_overdue(session, case)
    await escalate_if_overdue(session, case)

    step = await current_step(session, case)
    assert step is not None
    assert step.required_role == "reviewer"
    assert step.status == "pending"
