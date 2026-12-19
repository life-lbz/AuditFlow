"""案件 API：创建、上传、运行、重试、详情、轨迹。"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile
from fastapi.responses import Response
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from packages.core.config import get_settings
from packages.core.models import (
    Approval,
    ApprovalStep,
    Case,
    CaseStatus,
    Decision,
    Document,
    ExtractedField,
    FieldRevision,
)
from packages.core.money import normalize_amount
from packages.core.permissions import Action
from packages.core.state_machine import CaseEvent, GuardFailedError, TransitionError, transition
from packages.core.storage import get_storage
from packages.core.tracing import (
    EVENT_CASE_CREATED,
    EVENT_CONTENT_VERSION_BUMPED,
    EVENT_FIELD_REVISED,
    emit_trace,
    list_trace,
)
from packages.documents.parser import DocumentParseError
from packages.documents.service import ingest_document
from packages.documents.validation import (
    ALLOWED_EXTENSIONS,
    DocumentValidationError,
    safe_filename,
    validate_upload,
)
from packages.gateway.factory import get_gateway
from packages.orchestrator.orchestrator import CaseOrchestrator
from packages.rules.engine import parse_date
from packages.approval.routing import ensure_steps

from ..deps import (
    RequestIdentity,
    get_identity,
    get_role,
    get_user_id,
    lock_case,
    require,
    require_case_owner,
)
from ..schemas.case import (
    CaseCreate,
    CaseDetail,
    CaseOut,
    FieldRevise,
    RunRequest,
    RunResponse,
    TraceEventOut,
)
from ..services.case_service import build_case_detail, next_case_no
from packages.core.db import get_session
from packages.core.tracing import new_id

router = APIRouter(tags=["cases"])


async def _get_case(session: AsyncSession, case_id: str) -> Case:
    case = await session.get(Case, case_id)
    if case is None:
        raise HTTPException(status_code=404, detail=f"案件不存在: {case_id}")
    return case


async def _invalidate_case_results(session: AsyncSession, case: Case, *, reason: str) -> None:
    """内容变化后作废旧决策与旧审批：它们只对旧版本有效。"""
    from sqlalchemy import update

    await session.execute(
        update(Decision)
        .where(Decision.case_id == case.id, Decision.superseded == 0)
        .values(superseded=1)
    )
    await session.execute(
        update(Approval)
        .where(Approval.case_id == case.id, Approval.effective == 1)
        .values(effective=0)
    )
    # 旧审批链同步作废：新材料/字段修订后必须重新生成审批步骤
    await session.execute(
        update(ApprovalStep)
        .where(ApprovalStep.case_id == case.id, ApprovalStep.status == "pending")
        .values(status="skipped", comment="内容已变更，审批步骤作废")
    )
    await session.flush()


@router.post("/cases", response_model=CaseOut, status_code=201)
async def create_case(
    payload: CaseCreate,
    session: AsyncSession = Depends(get_session),
    role=Depends(get_role),
    user_id=Depends(get_user_id),
    identity: RequestIdentity = Depends(get_identity),
) -> CaseOut:
    """创建报销案件。"""
    require(role, Action.CREATE_CASE)

    case_id = new_id("case")
    trace_id = new_id("trace")
    case = Case(
        id=case_id,
        case_no=await next_case_no(session),
        employee_id=user_id,
        department_id=identity.department_id,
        employee_level=identity.level,
        city_tier=identity.city_tier,
        category=payload.category,
        amount=payload.amount,
        description=payload.description,
        expense_date=payload.expense_date,
        expense_items=[item.model_dump() for item in payload.expense_items] or None,
        payee_account=payload.payee_account.strip(),
        payee_bank=payload.payee_bank.strip(),
        contact_phone=payload.contact_phone.strip(),
        trace_id=trace_id,
    )
    session.add(case)
    await emit_trace(
        session,
        case_id=case_id,
        trace_id=trace_id,
        event_type=EVENT_CASE_CREATED,
        actor=user_id,
        payload={"input": payload.model_dump(mode="json") | {"employee_id": user_id}},
    )
    await session.commit()
    await session.refresh(case)
    return CaseOut.model_validate(case)


@router.get("/cases", response_model=list[CaseOut])
async def list_cases(
    status: str | None = Query(default=None, description="按状态过滤"),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    session: AsyncSession = Depends(get_session),
    role=Depends(get_role),
    user_id=Depends(get_user_id),
    identity: RequestIdentity = Depends(get_identity),
) -> list[CaseOut]:
    stmt = select(Case).order_by(Case.created_at.desc())
    if role.value == "employee":
        require(role, Action.VIEW_OWN_CASE)
        stmt = stmt.where(Case.employee_id == user_id)
    elif role.value == "manager":
        # 主管：本人单据 + 本部门单据（跨部门需财务或管理员查看）
        own = Case.employee_id == user_id
        if identity.department_id:
            stmt = stmt.where(own | (Case.department_id == identity.department_id))
        else:
            stmt = stmt.where(own)
    else:
        stmt = stmt.where(Case.status != "")  # 财务/管理员可看全部
    if status:
        # 支持逗号分隔的多状态（前端把「审核中」归并为多个技术状态）
        statuses = [item.strip() for item in status.split(",") if item.strip()]
        if len(statuses) > 1:
            stmt = stmt.where(Case.status.in_(statuses))
        elif statuses:
            stmt = stmt.where(Case.status == statuses[0])
    rows = (await session.execute(stmt.limit(limit).offset(offset))).scalars().all()
    return [CaseOut.model_validate(c) for c in rows]


@router.get("/cases/{case_id}", response_model=CaseDetail)
async def get_case(
    case_id: str,
    session: AsyncSession = Depends(get_session),
    role=Depends(get_role),
    user_id=Depends(get_user_id),
) -> CaseDetail:
    case = await _get_case(session, case_id)
    require_case_owner(role, user_id, case.employee_id)
    # 待审案件展示审批链：首次访问时按组织关系与金额阈值生成（幂等）
    if case.status == CaseStatus.WAITING_APPROVAL.value:
        await ensure_steps(session, case)
        await session.commit()
        await session.refresh(case)
    detail = await build_case_detail(session, case)
    return CaseDetail(**CaseOut.model_validate(case).model_dump(), **detail)


@router.post("/cases/{case_id}/documents", status_code=201,
             dependencies=[Depends(get_role), Depends(lock_case, scope="function")])
async def upload_document(
    case_id: str,
    file: UploadFile = File(...),
    declared_type: str | None = Form(default=None),
    session: AsyncSession = Depends(get_session),
    role=Depends(get_role),
    user_id=Depends(get_user_id),
) -> dict[str, Any]:
    """上传文档并立即完成解析与字段抽取。"""
    require(role, Action.MODIFY_FIELDS)
    case = await _get_case(session, case_id)
    require_case_owner(role, user_id, case.employee_id)
    if case.status == CaseStatus.NEEDS_INFO.value:
        limit = get_settings().max_resubmissions
        if case.submission_round - 1 >= limit:
            raise HTTPException(
                status_code=409,
                detail=f"补充材料次数已达上限（{limit} 次），请联系财务复核处理",
            )
    if case.status not in {
        CaseStatus.CREATED.value,
        CaseStatus.INGESTED.value,
        CaseStatus.NEEDS_INFO.value,
        CaseStatus.EXTRACTED.value,
        CaseStatus.EVIDENCE_READY.value,
        CaseStatus.VALIDATED.value,
        CaseStatus.DECIDED.value,
        CaseStatus.VERIFIED.value,
    }:
        raise HTTPException(status_code=409, detail="当前状态不可添加材料，请先申请退回补件")

    filename = safe_filename(file.filename)
    suffix = "." + filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
    if suffix not in ALLOWED_EXTENSIONS:
        raise HTTPException(status_code=400, detail=f"不支持的文档格式: {suffix or '(无扩展名)'}")

    settings = get_settings()
    existing = (
        await session.execute(select(func.count(Document.id)).where(Document.case_id == case_id))
    ).scalar() or 0
    if existing >= settings.max_documents_per_case:
        raise HTTPException(
            status_code=409, detail=f"单案件文档数已达上限 {settings.max_documents_per_case}"
        )

    max_bytes = settings.max_upload_mb * 1024 * 1024
    data = await file.read(max_bytes + 1)
    if not data:
        raise HTTPException(status_code=400, detail="文件内容为空")
    if len(data) > max_bytes:
        raise HTTPException(status_code=413, detail=f"文件超过 {settings.max_upload_mb}MB 限制")
    try:
        validate_upload(filename, data)
    except DocumentValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    # 新材料生成新版本：旧决策与旧审批立即失效，避免旧结论用于新内容
    # 待补材料阶段只登记新材料，旧结论在员工手动提交送审时才作废（保留缺口清单）
    if existing > 0 or case.status == CaseStatus.NEEDS_INFO.value:
        case.content_version += 1
        if case.status != CaseStatus.NEEDS_INFO.value:
            await _invalidate_case_results(session, case, reason="new_document")
        await emit_trace(
            session,
            case_id=case_id,
            trace_id=case.trace_id,
            event_type=EVENT_CONTENT_VERSION_BUMPED,
            actor=user_id,
            payload={
                "reason": "new_document",
                "content_version": case.content_version,
                "submission_round": case.submission_round,
                "document_count": existing,
            },
        )

    # 退回补件阶段上传的材料归属下一轮送审（轮次在员工手动提交时才推进）
    upload_round = case.submission_round + (1 if case.status == CaseStatus.NEEDS_INFO.value else 0)
    try:
        result = await ingest_document(
            session,
            get_gateway(),
            case_id=case_id,
            filename=filename,
            data=data,
            declared_type=declared_type,
            trace_id=case.trace_id,
            round_no=upload_round,
        )
    except DocumentParseError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    # 推进状态机：CREATED → INGESTED / NEEDS_INFO → EXTRACTED
    # 已产生中间结论的案件补材料时，统一回到 EXTRACTED 重新审核
    # 待补材料状态只保存材料，等员工手动点击「提交审核」再流转（见 run_case）
    await session.refresh(case)
    if case.status == CaseStatus.NEEDS_INFO.value:
        events = ()
    elif case.status in {
        CaseStatus.EVIDENCE_READY.value,
        CaseStatus.VALIDATED.value,
        CaseStatus.DECIDED.value,
        CaseStatus.VERIFIED.value,
    }:
        events = (CaseEvent.FIELDS_REVISED,)
    else:
        events = (CaseEvent.DOCUMENTS_UPLOADED,)
    for event in events:
        try:
            await transition(
                session,
                case_id,
                event,
                expected_version=case.state_version,
                actor=user_id,
                context={"documents": [result.document.id]},
            )
        except (TransitionError, GuardFailedError):
            pass  # 当前状态不接受该事件属正常（例如已进入 EXTRACTED）

    await session.commit()
    await session.refresh(case)
    return {
        "document_id": result.document.id,
        "document_type": result.document.type,
        "page_count": result.document.page_count,
        "ocr_backend": result.ocr_backend,
        "ocr_degraded": result.ocr_degraded,
        "fields": {
            k: {"value": v.value, "confidence": v.confidence} for k, v in (result.extraction.fields.items() if result.extraction else [])
        },
        "missing_fields": result.missing_fields,
        "errors": result.errors,
        "case_status": case.status,
    }


@router.patch("/cases/{case_id}/documents/{document_id}/fields/{field_id}",
              dependencies=[Depends(get_role), Depends(lock_case, scope="function")])
async def revise_field(
    case_id: str,
    document_id: str,
    field_id: str,
    payload: FieldRevise,
    session: AsyncSession = Depends(get_session),
    role=Depends(get_role),
    user_id=Depends(get_user_id),
) -> dict[str, Any]:
    """人工修订关键字段：记录前后值与原因，作废旧结论并触发重新审核。"""
    require(role, Action.MODIFY_FIELDS)
    case = await _get_case(session, case_id)
    require_case_owner(role, user_id, case.employee_id)
    if case.status in {
        CaseStatus.COMPLETED.value,
        CaseStatus.REJECTED.value,
        CaseStatus.ROLLED_BACK.value,
        CaseStatus.FAILED.value,
        CaseStatus.EXECUTING.value,
    }:
        raise HTTPException(status_code=409, detail=f"当前状态 {case.status} 不允许修改字段")

    document = await session.get(Document, document_id)
    if document is None or document.case_id != case_id:
        raise HTTPException(status_code=404, detail="文档不存在")
    field = await session.get(ExtractedField, field_id)
    if field is None or field.document_id != document_id:
        raise HTTPException(status_code=404, detail="字段不存在")

    normalized = _normalize_revised_value(field.field_name, payload.value)
    old_value = field.value
    old_confidence = field.confidence

    session.add(
        FieldRevision(
            id=new_id("rev"),
            case_id=case_id,
            document_id=document_id,
            field_id=field.id,
            field_name=field.field_name,
            old_value=old_value,
            new_value=payload.value,
            old_confidence=old_confidence,
            reason_code=payload.reason_code,
            comment=payload.comment,
            operator=user_id,
            case_version=case.content_version + 1,
        )
    )
    field.value = payload.value
    field.normalized_value = normalized
    field.source = "manual"
    field.confidence = 1.0
    field.revision = (field.revision or 0) + 1
    case.content_version += 1
    await _invalidate_case_results(session, case, reason="field_revision")
    await emit_trace(
        session,
        case_id=case_id,
        trace_id=case.trace_id,
        event_type=EVENT_FIELD_REVISED,
        actor=user_id,
        payload={
            "document_id": document_id,
            "field_id": field.id,
            "field_name": field.field_name,
            "old_value": old_value,
            "new_value": payload.value,
            "normalized_value": normalized,
            "reason_code": payload.reason_code,
            "comment": payload.comment,
            "content_version": case.content_version,
        },
    )

    try:
        await transition(
            session,
            case_id,
            CaseEvent.FIELDS_REVISED,
            expected_version=case.state_version,
            actor=user_id,
            context={"actor_role": role.value, "reason": payload.reason_code},
        )
    except (TransitionError, GuardFailedError):
        await session.commit()  # 当前状态无需回退时只保存字段修订
    await session.refresh(case)
    await session.refresh(field)

    return {
        "case_id": case_id,
        "document_id": document_id,
        "field_id": field.id,
        "field_name": field.field_name,
        "old_value": old_value,
        "new_value": payload.value,
        "normalized_value": normalized,
        "reason_code": payload.reason_code,
        "content_version": case.content_version,
        "case_status": case.status,
        "detail": "字段已修订，旧决策与审批已失效，请重新提交审核",
    }


def _normalize_revised_value(field_name: str, raw: str) -> str:
    if field_name in {"amount", "total_amount", "tax_amount"}:
        normalized = normalize_amount(raw)
        if normalized is None:
            raise HTTPException(status_code=400, detail="金额格式非法，请填写数字金额")
        return normalized
    if field_name in {"date", "transaction_time", "approved_at", "trip_start", "trip_end"}:
        parsed = parse_date(raw)
        if parsed is None:
            raise HTTPException(status_code=400, detail="日期格式非法，请使用 YYYY-MM-DD")
        return parsed.isoformat()
    return raw.strip()


@router.get("/cases/{case_id}/documents/{document_id}/pages/{page_no}/image")
async def get_page_image(
    case_id: str,
    document_id: str,
    page_no: int,
    session: AsyncSession = Depends(get_session),
    role=Depends(get_role),
    user_id=Depends(get_user_id),
):
    """返回文档页面原图（证据查看器使用）。"""
    from packages.core.models import DocumentPage

    require(role, Action.VIEW_TRACE)
    case = await _get_case(session, case_id)
    require_case_owner(role, user_id, case.employee_id)
    doc = await session.get(Document, document_id)
    if doc is None or doc.case_id != case_id:
        raise HTTPException(status_code=404, detail="文档不存在")
    page = (
        await session.execute(
            select(DocumentPage).where(
                DocumentPage.document_id == document_id, DocumentPage.page_no == page_no
            )
        )
    ).scalars().first()
    if page is None or not page.image_key:
        raise HTTPException(status_code=404, detail="页面图片不存在")
    try:
        content = await get_storage().get(page.image_key)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=500, detail=f"读取图片失败: {exc}") from exc
    media_type = "application/octet-stream"
    if content[:8].startswith(b"\x89PNG"):
        media_type = "image/png"
    elif content[:2] == b"\xff\xd8":
        media_type = "image/jpeg"
    elif content[:4] == b"RIFF" and content[8:12] == b"WEBP":
        media_type = "image/webp"
    return Response(content=content, media_type=media_type, headers={"Cache-Control": "private, no-store"})


@router.post("/cases/{case_id}/run", response_model=RunResponse,
             dependencies=[Depends(get_role), Depends(lock_case, scope="function")])
async def run_case(
    case_id: str,
    payload: RunRequest | None = None,
    session: AsyncSession = Depends(get_session),
    role=Depends(get_role),
    user_id=Depends(get_user_id),
) -> RunResponse:
    """启动工作流（POST /cases/{id}/run）。"""
    require(role, Action.MODIFY_FIELDS)
    case = await _get_case(session, case_id)
    require_case_owner(role, user_id, case.employee_id)

    if case.status in {
        CaseStatus.COMPLETED.value, CaseStatus.REJECTED.value, CaseStatus.ROLLED_BACK.value, CaseStatus.FAILED.value,
    }:
        raise HTTPException(status_code=409, detail=f"案件已终结（{case.status}），不可重跑")
    if case.status in {CaseStatus.EXECUTING.value, CaseStatus.WAITING_APPROVAL.value, CaseStatus.ESCALATED.value}:
        raise HTTPException(status_code=409, detail="请在审核工作台或当前处理环节继续操作")

    # 待补材料：员工补传材料后手动提交，这里才计入新的送审轮次并回到可编排状态
    if case.status == CaseStatus.NEEDS_INFO.value:
        limit = get_settings().max_resubmissions
        if case.submission_round - 1 >= limit:
            raise HTTPException(
                status_code=409,
                detail=f"补充材料次数已达上限（{limit} 次），请联系财务复核处理",
            )
        case.submission_round += 1
        await _invalidate_case_results(session, case, reason="resubmit")
        await transition(
            session,
            case_id,
            CaseEvent.DOCUMENTS_UPLOADED,
            expected_version=case.state_version,
            actor=user_id,
            context={"manual_resubmit": True},
        )
        await session.commit()
        await session.refresh(case)

    options = payload or RunRequest()
    if get_settings().is_production and options.mode != "single_agent_verifier":
        raise HTTPException(status_code=403, detail="生产案件必须使用标准审核模式")
    # 同一案件串行编排：多副本部署时由 Redis 锁保证，单副本降级为进程内锁
    orchestrator = CaseOrchestrator(session, get_gateway(), mode=options.mode, actor=user_id)
    result = await orchestrator.run(
        case_id, auto_submit=options.auto_submit and (
            not get_settings().is_production or get_settings().allow_auto_submit
        ),
    )

    return RunResponse(
        case_id=case_id,
        status=result.status,
        decision=result.decision,
        risk_level=result.risk_level,
        risk_score=result.risk_score,
        agent_used=result.agent_used,
        agent_triggers=result.agent_triggers,
        rule_failures=result.rule_failures,
        verifier_status=result.verifier_status,
        verifier_reason=result.verifier_reason,
        needs_approval=result.needs_approval,
        auto_submit_eligible=result.auto_submit_eligible,
        erp=result.erp,
        transitions=result.transitions,
        errors=result.errors,
    )


@router.post("/cases/{case_id}/retry", response_model=RunResponse,
             dependencies=[Depends(get_role), Depends(lock_case, scope="function")])
async def retry_case(
    case_id: str,
    payload: RunRequest | None = None,
    session: AsyncSession = Depends(get_session),
    role=Depends(get_role),
    user_id=Depends(get_user_id),
) -> RunResponse:
    """从检查点重试（POST /cases/{id}/retry）。

    适用于 FAILED / ESCALATED / NEEDS_INFO 等中间态：状态回退后按当前快照继续推进。
    """
    require(role, Action.MODIFY_FIELDS)
    case = await _get_case(session, case_id)
    require_case_owner(role, user_id, case.employee_id)
    options = payload or RunRequest()
    if get_settings().is_production and options.mode != "single_agent_verifier":
        raise HTTPException(status_code=403, detail="生产案件必须使用标准审核模式")

    # 已批准但结果未知：先按幂等键核对，避免因进程重启重新走分析流程
    if case.status == CaseStatus.EXECUTING.value:
        orchestrator = CaseOrchestrator(session, get_gateway(), actor=user_id)
        run = await orchestrator.reconcile_execution(case_id, actor=user_id)
        await session.refresh(case)
        return RunResponse(
            case_id=case_id,
            status=case.status,
            detail=(run.errors[0] if run.errors else "已按幂等键核对入账状态"),
            erp=run.erp,
            transitions=run.transitions,
            errors=run.errors,
        )

    if case.status in {
        CaseStatus.NEEDS_INFO.value,
        CaseStatus.EXTRACTED.value,
        CaseStatus.EVIDENCE_READY.value,
        CaseStatus.VALIDATED.value,
        CaseStatus.DECIDED.value,
        CaseStatus.VERIFIED.value,
    }:
        # 回到可继续编排的状态：NEEDS_INFO 补材料后重新抽取
        if case.status == CaseStatus.NEEDS_INFO.value:
            limit = get_settings().max_resubmissions
            if case.submission_round - 1 >= limit:
                raise HTTPException(
                    status_code=409,
                    detail=f"补充材料次数已达上限（{limit} 次），请联系财务复核处理",
                )
            case.submission_round += 1
            await _invalidate_case_results(session, case, reason="resubmit")
            await transition(
                session,
                case_id,
                CaseEvent.DOCUMENTS_UPLOADED,
                expected_version=case.state_version,
                actor=user_id,
                context={"documents": [d.id for d in case.documents]},
            )
        await session.commit()
        await session.refresh(case)
    elif case.status != CaseStatus.CREATED.value:
        raise HTTPException(status_code=409, detail=f"当前状态 {case.status} 不支持重试")

    orchestrator = CaseOrchestrator(session, get_gateway(), mode=options.mode, actor=user_id)
    result = await orchestrator.run(
        case_id, auto_submit=options.auto_submit and (
            not get_settings().is_production or get_settings().allow_auto_submit
        ),
    )
    return RunResponse(
        case_id=case_id,
        status=result.status,
        decision=result.decision,
        risk_level=result.risk_level,
        risk_score=result.risk_score,
        agent_used=result.agent_used,
        agent_triggers=result.agent_triggers,
        rule_failures=result.rule_failures,
        verifier_status=result.verifier_status,
        verifier_reason=result.verifier_reason,
        needs_approval=result.needs_approval,
        auto_submit_eligible=result.auto_submit_eligible,
        erp=result.erp,
        transitions=result.transitions,
        errors=result.errors,
    )


@router.get("/cases/{case_id}/trace", response_model=list[TraceEventOut])
async def get_trace(
    case_id: str,
    session: AsyncSession = Depends(get_session),
    role=Depends(get_role),
    user_id=Depends(get_user_id),
) -> list[TraceEventOut]:
    require(role, Action.VIEW_TRACE)
    case = await _get_case(session, case_id)
    require_case_owner(role, user_id, case.employee_id)
    events = await list_trace(session, case_id)
    return [TraceEventOut.model_validate(e) for e in events]


@router.get("/cases/{case_id}/replay")
async def replay_case(
    case_id: str,
    session: AsyncSession = Depends(get_session),
    role=Depends(get_role),
    user_id=Depends(get_user_id),
) -> dict[str, Any]:
    """确定性回放：按顺序重建案件处理过程，不产生任何副作用。"""
    require(role, Action.VIEW_TRACE)
    case = await _get_case(session, case_id)
    require_case_owner(role, user_id, case.employee_id)
    events = await list_trace(session, case_id)

    timeline: list[dict[str, Any]] = []
    for idx, event in enumerate(events, start=1):
        payload = event.payload_json or {}
        item: dict[str, Any] = {
            "seq": idx,
            "at": event.created_at.isoformat() if event.created_at else None,
            "event_type": event.event_type,
            "actor": event.actor,
            "duration_ms": event.duration_ms,
        }
        if event.event_type == "state_transition":
            item["summary"] = f"{payload.get('from')} → {payload.get('to')}（{payload.get('event')}）"
            item["transition"] = payload
        elif event.event_type == "document_extracted":
            item["summary"] = f"抽取 {len(payload.get('fields') or {})} 个字段"
            item["fields"] = payload.get("fields")
        elif event.event_type == "policy_retrieved":
            item["summary"] = f"命中 {len(payload.get('hits') or [])} 条制度条款"
            item["citations"] = payload.get("citations")
        elif event.event_type == "rule_evaluated":
            item["summary"] = f"{payload.get('rule_name')}={payload.get('status')}：{payload.get('message')}"
        elif event.event_type == "decision_made":
            dec = payload.get("decision") or {}
            item["summary"] = f"决策 {dec.get('decision')}（风险 {dec.get('risk_level')}）"
            item["decision"] = dec
        elif event.event_type == "verifier_finished":
            item["summary"] = f"验证 {payload.get('status')}：{payload.get('reason')}"
        elif event.event_type == "erp_executed":
            item["summary"] = f"ERP {payload.get('phase')}（{payload.get('status')}）"
        elif event.event_type == "tool_completed":
            item["summary"] = f"工具 {payload.get('tool_name') if 'tool_name' in payload else event.tool_name} {payload.get('status')}"
        else:
            item["summary"] = event.event_type
        timeline.append(item)

    return {
        "case_id": case_id,
        "final_status": case.status,
        "risk_level": case.risk_level,
        "event_count": len(events),
        "timeline": timeline,
        "note": "回放基于已持久化的 Trace 与模型/工具录制结果，不触发新的 ERP 副作用",
    }

