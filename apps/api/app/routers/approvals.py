"""人工审核 API（文档 §13：转人工、审批动作、审批记录）。"""

from __future__ import annotations

import hashlib
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from packages.core.db import get_session
from packages.core.models import Approval, Case, CaseStatus, Document, ExecutionTask
from packages.core.permissions import Action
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

from ..deps import get_role, get_user_id, lock_case, require, require_case_owner
from ..schemas.case import ApprovalCreate, ApprovalOut, CaseOut

router = APIRouter(tags=["approvals"])

# 审批动作 -> 状态机事件（terminate 与 reject 都终结案件，但审批记录保留原始动作语义）
_ACTION_TO_EVENT = {
    "approve": CaseEvent.APPROVED,
    "reject": CaseEvent.REJECTED,
    "request_info": CaseEvent.EVIDENCE_MISSING,
    "terminate": CaseEvent.REJECTED,
}


@router.get("/approvals/pending", response_model=list[CaseOut])
async def list_pending(
    session: AsyncSession = Depends(get_session),
    role=Depends(get_role),
) -> list[CaseOut]:
    """待审核案件列表（审核员与管理员可见）。"""
    require(role, Action.VIEW_PENDING_CASES)
    rows = (
        await session.execute(
            select(Case)
            .where(Case.status.in_([CaseStatus.WAITING_APPROVAL.value, CaseStatus.ESCALATED.value]))
            .order_by(Case.created_at)
        )
    ).scalars().all()
    return [CaseOut.model_validate(c) for c in rows]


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


@router.post("/cases/{case_id}/approvals", status_code=201,
             dependencies=[Depends(get_role), Depends(lock_case, scope="function")])
async def submit_approval(
    case_id: str,
    payload: ApprovalCreate,
    session: AsyncSession = Depends(get_session),
    role=Depends(get_role),
    user_id=Depends(get_user_id),
) -> dict[str, Any]:
    """提交审批动作（文档 §13.3：批准并提交 / 驳回 / 要求补材料 / 修改字段 / 终止）。

    审批会绑定案件当前的材料版本与摘要：如果审批过程中材料已被修改或页面已过期，
    旧审批不能用于新版本，必须重新审核。
    """
    require(role, Action.APPROVE_REJECT)
    case = await session.get(Case, case_id)
    if case is None:
        raise HTTPException(status_code=404, detail=f"案件不存在: {case_id}")
    if case.status not in {CaseStatus.WAITING_APPROVAL.value, CaseStatus.ESCALATED.value}:
        raise HTTPException(
            status_code=409,
            detail=f"案件当前状态 {case.status} 不在待审核环节，无法提交审批",
        )
    if payload.expected_version is not None and payload.expected_version != case.state_version:
        raise HTTPException(
            status_code=409,
            detail="案件状态已变化（页面版本过期），请刷新后重新审批",
        )

    # 同一材料版本不允许重复批准（防重复点击 / 双审核员并发）
    if payload.action == "approve":
        duplicated = (
            await session.execute(
                select(Approval).where(
                    Approval.case_id == case_id,
                    Approval.action == "approve",
                    Approval.effective == 1,
                    Approval.case_version == case.content_version,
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
            "case_version": case.content_version,
            "submission_round": case.submission_round,
            "material_digest": digest[:16],
            "reason_code": payload.reason_code,
        },
    )

    # modify_fields：仅记录意见，要求员工/审核员修改后重新运行
    if payload.action == "modify_fields":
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
        # 批准与执行待办同事务提交：即使进程随后崩溃，也能按幂等键继续核对
        fields = await load_case_fields(session, case_id)
        task = await orchestrator.build_execution_task(
            case,
            vendor=str(fields.values.get("vendor") or ""),
            approval_id=approval.id,
        )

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
