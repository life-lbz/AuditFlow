"""案件相关服务层：详情聚合、缺失材料判断。"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from packages.core.config import get_settings
from packages.core.models import (
    Approval,
    ApprovalStep,
    Case,
    CaseStatus,
    Check,
    Decision,
    Document,
    ErpTransaction,
    Evidence,
    ExecutionTask,
    FieldRevision,
    TraceEvent,
    User,
)
from packages.core.state_machine import TERMINAL_STATES, allowed_events
from packages.documents.schema import DOCUMENT_TYPE_LABELS, FIELD_LABELS, REQUIRED_DOCUMENTS

STEP_LABELS = {"manager": "部门主管", "reviewer": "财务复核", "admin": "管理员终审"}
STEP_STATUS_LABELS = {
    "pending": "待处理",
    "approved": "已通过",
    "rejected": "已驳回",
    "skipped": "已作废",
}


async def next_case_no(session: AsyncSession, prefix: str = "BX") -> str:
    """生成业务单号：前缀 + 日期 + 当日流水，如 BX20261219-0007。"""
    day = datetime.now().strftime("%Y%m%d")
    rows = (
        await session.execute(
            select(Case.case_no).where(Case.case_no.like(f"{prefix}{day}-%"))
        )
    ).scalars().all()
    max_seq = 0
    for value in rows:
        try:
            max_seq = max(max_seq, int(value.rsplit("-", 1)[1]))
        except (AttributeError, IndexError, ValueError):
            continue
    return f"{prefix}{day}-{max_seq + 1:04d}"


async def build_case_detail(session: AsyncSession, case: Case) -> dict[str, Any]:
    """聚合案件详情（字段、证据、规则、决策、审批、ERP 一次返回）。

    数据库查询次数：1 次 Document（带 selectin 预取 pages + extracted_fields）
    + 1 次 Evidence + 1 次 Check + 1 次 Decision + 1 次 Approval + 1 次 ErpTransaction
    = 6 次；原实现在每个 document 上循环查 pages + fields，文档数 N 时为 2 + 3N + 2。
    """
    docs = (
        await session.execute(
            select(Document)
            .where(Document.case_id == case.id)
            .order_by(Document.created_at)
        )
    ).scalars().all()

    evidence_all = (
        await session.execute(
            select(Evidence).where(Evidence.case_id == case.id)
        )
    ).scalars().all()
    evidence_rows = [e for e in evidence_all if e.source_type != "policy"]
    policy_rows = [e for e in evidence_all if e.source_type == "policy"]

    checks = (
        await session.execute(
            select(Check)
            .where(Check.case_id == case.id, Check.submission_round == case.submission_round)
            .order_by(Check.created_at)
        )
    ).scalars().all()

    latest_decision = (
        await session.execute(
            select(Decision)
            .where(Decision.case_id == case.id)
            .order_by(Decision.created_at.desc())
        )
    ).scalars().first()
    if latest_decision is not None and latest_decision.superseded:
        # 内容已变更：旧结论整体失效，不再展示旧规则结果
        decision = None
        checks = []
    else:
        decision = latest_decision
        # 同一轮次可能因字段修订重跑多次，只展示与最新决策同一内容版本的规则结果
        if decision is not None:
            checks = [c for c in checks if c.case_version == decision.case_version]

    approvals = (
        await session.execute(
            select(Approval)
            .where(Approval.case_id == case.id)
            .order_by(Approval.created_at)
        )
    ).scalars().all()

    erp_txn = (
        await session.execute(
            select(ErpTransaction)
            .where(ErpTransaction.case_id == case.id)
            .order_by(ErpTransaction.created_at.desc())
        )
    ).scalars().first()

    execution_task = (
        await session.execute(
            select(ExecutionTask)
            .where(ExecutionTask.case_id == case.id)
            .order_by(ExecutionTask.created_at.desc())
        )
    ).scalars().first()

    revisions = (
        await session.execute(
            select(FieldRevision)
            .where(FieldRevision.case_id == case.id)
            .order_by(FieldRevision.created_at)
        )
    ).scalars().all()

    step_rows = (
        await session.execute(
            select(ApprovalStep)
            .where(ApprovalStep.case_id == case.id)
            .order_by(ApprovalStep.submission_round, ApprovalStep.step_no)
        )
    ).scalars().all()
    step_user_ids = {s.assignee_id for s in step_rows} | {s.approver_id for s in step_rows}
    step_user_ids.discard(None)
    step_names: dict[str, str] = {}
    if step_user_ids:
        users = (
            await session.execute(select(User).where(User.id.in_(step_user_ids)))
        ).scalars().all()
        step_names = {u.id: (u.display_name or u.username) for u in users}

    document_items: list[dict[str, Any]] = []
    extracted: dict[str, Any] = {}
    for doc in docs:
        document_items.append(
            {
                "id": doc.id,
                "type": doc.type,
                "type_label": DOCUMENT_TYPE_LABELS.get(doc.type, doc.type),
                "storage_key": doc.storage_key,
                "sha256": doc.sha256,
                "page_count": doc.page_count,
                "round_no": doc.round_no,
                "created_at": doc.created_at.isoformat() if doc.created_at else None,
                "pages": [
                    {
                        "page_no": p.page_no,
                        "ocr_text": p.ocr_text,
                        "image_key": p.image_key,
                        "image_url": f"/cases/{case.id}/documents/{doc.id}/pages/{p.page_no}/image"
                        if p.image_key
                        else None,
                    }
                    for p in doc.pages
                ],
                "fields": [
                    {
                        "id": f.id,
                        "field_name": f.field_name,
                        "field_label": FIELD_LABELS.get(f.field_name, f.field_name),
                        "value": f.value,
                        "raw_text": f.raw_text,
                        "normalized_value": f.normalized_value,
                        "source": f.source,
                        "revision": f.revision,
                        "confidence": f.confidence,
                        "page_no": f.page_no,
                        "bbox": f.bbox,
                    }
                    for f in doc.extracted_fields
                ],
            }
        )
        for f in doc.extracted_fields:
            extracted.setdefault(
                f.field_name,
                {
                    "field_id": f.id,
                    "value": f.value,
                    "normalized_value": f.normalized_value,
                    "source": f.source,
                    "revision": f.revision,
                    "confidence": f.confidence,
                    "label": FIELD_LABELS.get(f.field_name, f.field_name),
                    "document_id": doc.id,
                },
            )

    present_types = {d.type for d in docs}
    missing_documents = [
        DOCUMENT_TYPE_LABELS.get(t.value, t.value)
        for t in REQUIRED_DOCUMENTS.get(case.category, ())
        if t.value not in present_types
    ]

    # 待补材料：补充次数按送审轮次换算（首轮为 1，每补一次 +1），并给出具体缺口项
    resubmit_count = max(case.submission_round - 1, 0)
    resubmit_limit = get_settings().max_resubmissions
    missing_items: list[str] = []
    status_reasons: list[str] = []
    abnormal_statuses = {
        CaseStatus.NEEDS_INFO.value,
        CaseStatus.ESCALATED.value,
        CaseStatus.FAILED.value,
        CaseStatus.REJECTED.value,
    }
    if case.status in abnormal_statuses:
        trace_rows = (
            await session.execute(
                select(TraceEvent)
                .where(
                    TraceEvent.case_id == case.id,
                    TraceEvent.event_type.in_(("decision_made", "verifier_finished")),
                )
                .order_by(TraceEvent.created_at.desc())
                .limit(20)
            )
        ).scalars().all()
        latest_decision_trace = next(
            (t for t in trace_rows if t.event_type == "decision_made"), None
        )
        latest_verifier_trace = next(
            (t for t in trace_rows if t.event_type == "verifier_finished"), None
        )
        if latest_decision_trace is not None:
            decision_payload = (latest_decision_trace.payload_json or {}).get("decision") or {}
            missing_items = [
                str(item).strip()
                for item in (decision_payload.get("missing_items") or [])
                if str(item).strip()
            ]
            summary = str(decision_payload.get("summary") or "").strip()
            if summary:
                status_reasons.append(summary)
        if latest_verifier_trace is not None:
            verifier_payload = latest_verifier_trace.payload_json or {}
            if verifier_payload.get("status") == "failed" and verifier_payload.get("reason"):
                status_reasons.append(f"验证未通过：{verifier_payload['reason']}")
        if case.status in {CaseStatus.FAILED.value, CaseStatus.ESCALATED.value}:
            for check in checks:
                if check.status == "failed":
                    message = (check.result_json or {}).get("message") or check.rule_name
                    status_reasons.append(f"规则未通过：{message}")
        if case.status == CaseStatus.REJECTED.value:
            reject_approvals = [a for a in approvals if a.action == "reject" and a.comment]
            if reject_approvals:
                status_reasons.insert(0, f"驳回原因：{reject_approvals[-1].comment}")
        status_reasons = list(dict.fromkeys(s.strip() for s in status_reasons if s.strip()))[:6]
    can_resubmit = (
        case.status == CaseStatus.NEEDS_INFO.value and resubmit_count < resubmit_limit
    )
    employee = await session.get(User, case.employee_id)
    employee_name = (employee.display_name or case.employee_id) if employee else case.employee_id

    return {
        "employee_name": employee_name,
        "documents": document_items,
        "extracted_fields": extracted,
        "evidence": [
            {
                "id": e.id,
                "source_type": e.source_type,
                "source_id": e.source_id,
                "page_no": e.page_no,
                "bbox": e.bbox,
                "quote": e.quote,
                "score": e.score,
            }
            for e in evidence_rows
        ],
        "policy_evidence": [
            {
                "id": e.id,
                "source_type": e.source_type,
                "source_id": e.source_id,
                "page_no": e.page_no,
                "quote": e.quote,
                "score": e.score,
                "citation": f"{e.source_type}:{e.source_id}",
            }
            for e in policy_rows
        ],
        "checks": [
            {
                "id": c.id,
                "rule_name": c.rule_name,
                "rule_version": c.rule_version,
                "status": c.status,
                "severity": c.severity,
                "message": (c.result_json or {}).get("message", ""),
                "evidence_ids": (c.result_json or {}).get("evidence_ids", []),
                "input_json": c.input_json,
                "result_json": c.result_json,
                "created_at": c.created_at.isoformat() if c.created_at else None,
            }
            for c in checks
        ],
        "decision": (
            {
                "id": decision.id,
                "decision": decision.decision,
                "confidence": decision.confidence,
                "risk_level": decision.risk_level,
                "reason": decision.reason,
                "evidence_ids": decision.evidence_ids or [],
                "case_version": decision.case_version,
                "submission_round": decision.submission_round,
                "superseded": decision.superseded,
                "created_at": decision.created_at.isoformat() if decision.created_at else None,
            }
            if decision
            else None
        ),
        "approvals": [
            {
                "id": a.id,
                "reviewer_id": a.reviewer_id,
                "action": a.action,
                "comment": a.comment,
                "case_version": a.case_version,
                "submission_round": a.submission_round,
                "material_digest": a.material_digest,
                "reason_code": a.reason_code,
                "effective": a.effective,
                "created_at": a.created_at.isoformat() if a.created_at else None,
            }
            for a in approvals
        ],
        "erp_transaction": (
            {
                "id": erp_txn.id,
                "erp_id": erp_txn.erp_id,
                "status": erp_txn.status,
                "idempotency_key": erp_txn.idempotency_key,
                "result_json": erp_txn.result_json,
            }
            if erp_txn
            else None
        ),
        "execution_task": (
            {
                "id": execution_task.id,
                "status": execution_task.status,
                "attempts": execution_task.attempts,
                "max_attempts": execution_task.max_attempts,
                "idempotency_key": execution_task.idempotency_key,
                "case_version": execution_task.case_version,
                "last_error": execution_task.last_error,
                "result_json": execution_task.result_json,
            }
            if execution_task
            else None
        ),
        "field_revisions": [
            {
                "id": r.id,
                "field_name": r.field_name,
                "old_value": r.old_value,
                "new_value": r.new_value,
                "reason_code": r.reason_code,
                "comment": r.comment,
                "operator": r.operator,
                "case_version": r.case_version,
                "created_at": r.created_at.isoformat() if r.created_at else None,
            }
            for r in revisions
        ],
        "approval_steps": [
            {
                "id": s.id,
                "step_no": s.step_no,
                "required_role": s.required_role,
                "required_role_label": STEP_LABELS.get(s.required_role, s.required_role),
                "department_id": s.department_id,
                "assignee_id": s.assignee_id,
                "assignee_name": step_names.get(s.assignee_id or "", ""),
                "status": s.status,
                "status_label": STEP_STATUS_LABELS.get(s.status, s.status),
                "action": s.action,
                "comment": s.comment,
                "approver_id": s.approver_id,
                "approver_name": s.approver_name or step_names.get(s.approver_id or "", ""),
                "case_version": s.case_version,
                "submission_round": s.submission_round,
                "created_at": s.created_at.isoformat() if s.created_at else None,
                "acted_at": s.acted_at.isoformat() if s.acted_at else None,
                "due_at": s.due_at.isoformat() if s.due_at else None,
                "escalated_at": s.escalated_at.isoformat() if s.escalated_at else None,
            }
            for s in step_rows
        ],
        "trace_url": f"/cases/{case.id}/trace",
        "allowed_events": [e.value for e in allowed_events(case.status)],
        "missing_documents": missing_documents,
        "missing_items": missing_items,
        "resubmit_count": resubmit_count,
        "resubmit_limit": resubmit_limit,
        "can_resubmit": can_resubmit,
        "status_reasons": status_reasons,
    }


def is_terminal(status: str) -> bool:
    return status in {s.value for s in TERMINAL_STATES}
