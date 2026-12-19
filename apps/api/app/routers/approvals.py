"""人工审核 API（支持多级审批）。

审批链按组织关系与金额阈值生成（packages/approval/routing.py）：
部门主管 → 财务复核 → 管理员终审。非最终步骤批准后案件仍停留在 WAITING_APPROVAL，
最终步骤批准才创建执行待办并推进 ERP。
"""

from __future__ import annotations

import hashlib
from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from packages.approval.routing import (
    APPROVED,
    PENDING,
    REJECTED,
    SKIPPED,
    STEP_LABELS,
    current_step,
    ensure_steps,
    escalate_if_overdue,
    resolve_steps,
    step_matches,
)
from packages.core.db import get_session
from packages.core.models import Approval, ApprovalStep, Case, CaseStatus, Document, ExecutionTask, User
from packages.core.permissions import Action, Role
from packages.core.state_machine import (
    CaseEvent,
    GuardFailedError,
    OptimisticLockError,
    TransitionError,
    transition,
)
from packages.core.tracing import EVENT_APPROVAL_RECEIVED, emit_trace, new_id
from packages.documents.extractor import load_case_fields
from packages.gateway.factory import get_gateway
from packages.orchestrator.orchestrator import CaseOrchestrator

from ..deps import RequestIdentity, get_identity, get_role, get_user_id, lock_case, require, require_case_owner
from ..schemas.case import ApprovalCreate, ApprovalOut, CaseOut

router = APIRouter(tags=["approvals"])

# 审批动作 -> 状态机事件（terminate 与 reject 都终结案件，但审批记录保留原始动作语义）
_ACTION_TO_EVENT = {
    "approve": CaseEvent.APPROVED,
    "reject": CaseEvent.REJECTED,
    "request_info": CaseEvent.EVIDENCE_MISSING,
    "terminate": CaseEvent.REJECTED,
}

_PENDING_STATUSES = {CaseStatus.WAITING_APPROVAL.value, CaseStatus.ESCALATED.value}


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _step_payload(step: ApprovalStep, names: dict[str, str] | None = None) -> dict[str, Any]:
    names = names or {}
    return {
        "id": step.id,
        "step_no": step.step_no,
        "required_role": step.required_role,
        "required_role_label": STEP_LABELS.get(step.required_role, step.required_role),
        "department_id": step.department_id,
        "assignee_id": step.assignee_id,
        "assignee_name": names.get(step.assignee_id or "", ""),
        "status": step.status,
        "action": step.action,
        "comment": step.comment,
        "approver_id": step.approver_id,
        "approver_name": step.approver_name,
        "case_version": step.case_version,
        "submission_round": step.submission_round,
        "created_at": step.created_at,
        "due_at": step.due_at,
        "escalated_at": step.escalated_at,
        "acted_at": step.acted_at,
    }


async def _user_names(session: AsyncSession, user_ids: set[str]) -> dict[str, str]:
    ids = {i for i in user_ids if i}
    if not ids:
        return {}
    rows = (await session.execute(select(User).where(User.id.in_(ids)))).scalars().all()
    return {row.id: (row.display_name or row.username) for row in rows}


async def _visible_for(
    session: AsyncSession,
    case: Case,
    identity: RequestIdentity,
) -> bool:
    """判断待审案件是否属于当前处理人。"""
    if identity.role == Role.ADMIN:
        return True
    if case.status == CaseStatus.ESCALATED.value:
        return identity.role == Role.REVIEWER
    step = await current_step(session, case)
    if step is None:
        specs = await resolve_steps(session, case)
        if not specs:
            return False
        spec = specs[0]
        if identity.role.value != spec.required_role:
            return False
        if spec.assignee_id:
            return spec.assignee_id == identity.user_id
        return True
    return step_matches(
        step,
        role=identity.role.value,
        user_id=identity.user_id,
        department_id=identity.department_id,
    )


@router.get("/approvals/pending", response_model=list[CaseOut])
async def list_pending(
    session: AsyncSession = Depends(get_session),
    identity: RequestIdentity = Depends(get_identity),
) -> list[CaseOut]:
    """待审核案件列表：主管看本部门、财务看财务节点、管理员看全部。"""
    require(identity.role, Action.VIEW_PENDING_CASES)
    rows = (
        await session.execute(
            select(Case)
            .where(Case.status.in_([CaseStatus.WAITING_APPROVAL.value, CaseStatus.ESCALATED.value]))
            .order_by(Case.created_at)
        )
    ).scalars().all()
    visible: list[Case] = []
    touched = False
    for case in rows:
        if case.status == CaseStatus.WAITING_APPROVAL.value:
            await ensure_steps(session, case)
            await escalate_if_overdue(session, case)
            touched = True
        if await _visible_for(session, case, identity):
            visible.append(case)
    if touched:
        await session.commit()
    return [CaseOut.model_validate(c) for c in visible]


@router.get("/cases/{case_id}/approvals", response_model=list[ApprovalOut])
async def list_approvals(
    case_id: str,
    session: AsyncSession = Depends(get_session),
    role=Depends(get_role),
    user_id=Depends(get_user_id),
) -> list[ApprovalOut]:
    require(role, Action.VIEW_TRACE)
    case = await session.get(Case, case_id)
    if case is None:
        raise HTTPException(status_code=404, detail="报销单不存在")
    require_case_owner(role, user_id, case.employee_id)
    rows = (
        await session.execute(
            select(Approval).where(Approval.case_id == case_id).order_by(Approval.created_at)
        )
    ).scalars().all()
    return [ApprovalOut.model_validate(a) for a in rows]


@router.get("/cases/{case_id}/approval-steps")
async def list_approval_steps(
    case_id: str,
    session: AsyncSession = Depends(get_session),
    identity: RequestIdentity = Depends(get_identity),
) -> dict[str, Any]:
    """当前送审轮次的审批链（含每一步处理人、状态与意见）。"""
    require(identity.role, Action.VIEW_TRACE)
    case = await session.get(Case, case_id)
    if case is None:
        raise HTTPException(status_code=404, detail="报销单不存在")
    require_case_owner(identity.role, identity.user_id, case.employee_id)
    if case.status == CaseStatus.WAITING_APPROVAL.value:
        steps = await ensure_steps(session, case)
        await session.commit()
    else:
        from packages.approval.routing import load_round_steps

        steps = await load_round_steps(session, case)
    names = await _user_names(session, {s.assignee_id for s in steps} | {s.approver_id for s in steps})
    pending = next((s for s in steps if s.status == PENDING), None)
    return {
        "case_id": case_id,
        "status": case.status,
        "steps": [_step_payload(step, names) for step in steps],
        "current_step_no": pending.step_no if pending else None,
        "can_act": bool(pending)
        and step_matches(
            pending,
            role=identity.role.value,
            user_id=identity.user_id,
            department_id=identity.department_id,
        ),
    }


@router.post("/cases/{case_id}/approvals", status_code=201,
             dependencies=[Depends(get_role), Depends(lock_case, scope="function")])
async def submit_approval(
    case_id: str,
    payload: ApprovalCreate,
    session: AsyncSession = Depends(get_session),
    identity: RequestIdentity = Depends(get_identity),
) -> dict[str, Any]:
    """提交审批动作（批准并提交 / 驳回 / 要求补材料 / 修改字段 / 终止）。

    审批会绑定案件当前的材料版本与摘要：如果审批过程中材料已被修改或页面已过期，
    旧审批不能用于新版本，必须重新审核。
    """
    role = identity.role
    user_id = identity.user_id
    require(role, Action.APPROVE_REJECT)
    case = await session.get(Case, case_id)
    if case is None:
        raise HTTPException(status_code=404, detail=f"案件不存在: {case_id}")
    if case.status not in _PENDING_STATUSES:
        raise HTTPException(
            status_code=409,
            detail=f"案件当前状态 {case.status} 不在待审核环节，无法提交审批",
        )
    if payload.expected_version is not None and payload.expected_version != case.state_version:
        raise HTTPException(
            status_code=409,
            detail="案件状态已变化（页面版本过期），请刷新后重新审批",
        )
    if user_id == case.employee_id:
        raise HTTPException(status_code=403, detail="不能审批自己提交的报销单")

    step: ApprovalStep | None = None
    if case.status == CaseStatus.WAITING_APPROVAL.value:
        await ensure_steps(session, case)
        step = await escalate_if_overdue(session, case)
        if step is None:
            raise HTTPException(status_code=409, detail="当前送审轮次的审批链已结束，请刷新案件状态")
        if not step_matches(
            step,
            role=role.value,
            user_id=user_id,
            department_id=identity.department_id,
        ):
            raise HTTPException(
                status_code=403,
                detail=f"当前审批节点为「{STEP_LABELS.get(step.required_role, step.required_role)}」，"
                "无权处理该步骤",
            )

    # 同一审核人对同一材料版本不允许重复批准（防重复点击 / 并发双提交）
    # 升级件（ESCALATED）需要财务复核再次确认后才会进入入账，不能按版本号拦截
    if payload.action == "approve" and case.status == CaseStatus.WAITING_APPROVAL.value:
        duplicated = (
            await session.execute(
                select(Approval).where(
                    Approval.case_id == case_id,
                    Approval.action == "approve",
                    Approval.effective == 1,
                    Approval.case_version == case.content_version,
                    Approval.reviewer_id == user_id,
                )
            )
        ).scalars().first()
        if duplicated is not None:
            raise HTTPException(status_code=409, detail="当前材料版本已批准，无需重复提交")

    digest = await _material_digest(session, case_id)
    approval = Approval(
        id=new_id("appr"),
        case_id=case_id,
        reviewer_id=user_id,
        action=payload.action,
        comment=payload.comment,
        case_version=case.content_version,
        submission_round=case.submission_round,
        material_digest=digest,
        reason_code=payload.reason_code,
    )
    session.add(approval)
    await emit_trace(
        session,
        case_id=case_id,
        trace_id=case.trace_id,
        event_type=EVENT_APPROVAL_RECEIVED,
        actor=user_id,
        payload={
            "action": payload.action,
            "comment": payload.comment,
            "role": role.value,
            "step_no": step.step_no if step else None,
            "case_version": case.content_version,
            "submission_round": case.submission_round,
            "material_digest": digest[:16],
            "reason_code": payload.reason_code,
        },
    )
    approver_name = identity.display_name or identity.username or user_id

    # modify_fields：仅记录意见，要求员工/审核员修改后重新运行
    if payload.action == "modify_fields":
        if step is not None:
            step.comment = payload.comment
        await session.commit()
        return {
            "case_id": case_id,
            "action": "modify_fields",
            "status": case.status,
            "detail": "已记录修改意见，请修改材料或字段后调用 /cases/{id}/retry 重新运行",
        }

    event = _ACTION_TO_EVENT[payload.action]
    task: ExecutionTask | None = None
    orchestrator = CaseOrchestrator(session, get_gateway(), actor=user_id)

    if payload.action == "approve":
        is_final = not await _has_later_pending(session, case, step)
        if step is not None:
            step.status = APPROVED
            step.action = payload.action
            step.comment = payload.comment
            step.approver_id = user_id
            step.approver_name = approver_name
            step.acted_at = _utcnow()
        if not is_final:
            # 非最终步骤：案件仍停留在待审批，等待下一级处理
            await session.commit()
            next_step = await current_step(session, case)
            names = (
                await _user_names(session, {next_step.assignee_id} if next_step and next_step.assignee_id else set())
                if next_step
                else {}
            )
            return {
                "case_id": case_id,
                "action": payload.action,
                "status": case.status,
                "step_no": step.step_no if step else None,
                "next_step": _step_payload(next_step, names) if next_step else None,
                "detail": (
                    f"已通过第 {step.step_no} 级审批，流转至"
                    f"「{STEP_LABELS.get(next_step.required_role, next_step.required_role)}」"
                    if next_step and step
                    else "已通过当前审批节点"
                ),
            }
        # 最终步骤：沿用原有批准入账逻辑
        fields = await load_case_fields(session, case_id)
        task = await orchestrator.build_execution_task(
            case,
            vendor=str(fields.values.get("vendor") or ""),
            approval_id=approval.id,
        )
    else:
        if step is not None:
            step.status = REJECTED if payload.action in {"reject", "terminate"} else SKIPPED
            step.action = payload.action
            step.comment = payload.comment
            step.approver_id = user_id
            step.approver_name = approver_name
            step.acted_at = _utcnow()
        # 其余未处理步骤随本轮结束一起作废
        rows = (
            await session.execute(
                select(ApprovalStep).where(
                    ApprovalStep.case_id == case_id,
                    ApprovalStep.status == PENDING,
                )
            )
        ).scalars().all()
        for row in rows:
            if step is not None and row.id == step.id:
                continue
            row.status = SKIPPED
            row.comment = f"{row.comment}\n[作废] {payload.action}".strip()
            row.acted_at = _utcnow()

    try:
        case = await transition(
            session,
            case_id,
            event,
            expected_version=case.state_version,
            actor=user_id,
            context={"actor_role": role.value},
        )
    except TransitionError as exc:
        await session.rollback()
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except GuardFailedError as exc:
        await session.rollback()
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except OptimisticLockError as exc:
        await session.rollback()
        raise HTTPException(status_code=409, detail=str(exc)) from exc

    await session.commit()
    await session.refresh(case)

    result: dict[str, Any] = {
        "case_id": case_id,
        "action": payload.action,
        "status": case.status,
        "detail": "",
    }

    # 批准后执行 ERP；锁住案件避免与 run/retry 并发
    if payload.action == "approve":
        run = await orchestrator.execute_after_approval(
            case_id,
            approved_by=user_id,
            auto_submit=True,
            task_id=task.id if task else None,
        )
        await session.refresh(case)
        result.update(
            {
                "status": case.status,
                "erp": run.erp,
                "execution_task_id": task.id if task else None,
                "errors": run.errors,
                "detail": "已完成入账" if case.status == CaseStatus.COMPLETED.value else (
                    (run.erp or {}).get("message") or "已记录审批结果，请查看入账状态"
                ),
            }
        )
    elif payload.action == "request_info":
        result["detail"] = "已要求补充材料，案件进入 NEEDS_INFO"
    else:
        result["detail"] = "案件已驳回并终结"

    return result


async def _has_later_pending(
    session: AsyncSession, case: Case, step: ApprovalStep | None
) -> bool:
    """当前步骤之后是否还有未处理步骤。"""
    rows = (
        await session.execute(
            select(ApprovalStep).where(
                ApprovalStep.case_id == case.id,
                ApprovalStep.status == PENDING,
            )
        )
    ).scalars().all()
    for row in rows:
        if step is not None and row.id == step.id:
            continue
        if step is None or row.step_no > step.step_no:
            return True
    return False


@router.post("/cases/{case_id}/reconcile",
             dependencies=[Depends(get_role), Depends(lock_case, scope="function")])
async def reconcile_case(
    case_id: str,
    session: AsyncSession = Depends(get_session),
    role=Depends(get_role),
    user_id=Depends(get_user_id),
) -> dict[str, Any]:
    """按原幂等键核对入账状态；未知结果可有上限重试，超过上限转人工。"""
    require(role, Action.APPROVE_REJECT)
    case = await session.get(Case, case_id)
    if case is None:
        raise HTTPException(status_code=404, detail=f"案件不存在: {case_id}")
    if case.status not in {CaseStatus.EXECUTING.value, CaseStatus.ESCALATED.value}:
        raise HTTPException(
            status_code=409,
            detail=f"当前状态 {case.status} 无需核对入账",
        )
    orchestrator = CaseOrchestrator(session, get_gateway(), actor=user_id)
    run = await orchestrator.reconcile_execution(case_id, actor=user_id)
    await session.refresh(case)
    return {
        "case_id": case_id,
        "status": case.status,
        "erp": run.erp,
        "errors": run.errors,
        "transitions": run.transitions,
    }


async def _material_digest(session: AsyncSession, case_id: str) -> str:
    hashes = (
        await session.execute(
            select(Document.sha256).where(Document.case_id == case_id).order_by(Document.sha256)
        )
    ).scalars().all()
    return hashlib.sha256("|".join(hashes).encode("utf-8")).hexdigest()
