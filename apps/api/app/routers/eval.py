"""评测 API（文档 §19、§15：POST /eval/runs、GET /eval/runs/{id}）。"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from packages.core.config import PROJECT_ROOT, get_settings
from packages.core.db import get_session
from packages.core.models import Approval, Case, Decision, Document, EvalCase, EvalRun
from packages.core.storage import get_storage
from packages.gateway.factory import get_gateway
from packages.evals.runner import EvalRunner

from ..deps import get_role


def require_eval_access(role=Depends(get_role)) -> None:
    if get_settings().is_production:
        raise HTTPException(status_code=404, detail="评测服务应独立部署")
    if role.value != "admin":
        raise HTTPException(status_code=403, detail="只有管理员可以访问评测")


router = APIRouter(tags=["eval"], dependencies=[Depends(require_eval_access)])


class EvalRunRequest(BaseModel):
    suite: str = "auditflow-v1"
    mode: Literal[
        "fixed_workflow",
        "single_agent",
        "single_agent_verifier",
        "single_agent_verifier_researcher",
    ] = "single_agent_verifier"
    limit: int = Field(default=30, ge=1, le=120, description="同步执行上限 120 条；全量请用 CLI")
    auto_submit: bool = False
    tags: list[str] | None = None


@router.post("/eval/runs")
async def start_eval_run(
    payload: EvalRunRequest,
    session: AsyncSession = Depends(get_session),
) -> dict[str, Any]:
    """执行一次评测并返回完整指标。

    说明：为保持接口简单，这里同步执行（受 limit 约束）。
    全量 120 条及 4 组对照实验请使用：
        python -m packages.evals.runner --compare --out data/eval_report.json
    """
    if payload.auto_submit and (not get_settings().mock_erp_inprocess or get_settings().erp_base_url):
        raise HTTPException(status_code=403, detail="评测提交只支持进程内模拟 ERP")
    runner = EvalRunner(session, get_gateway())
    report = await runner.run(
        suite=payload.suite,
        mode=payload.mode,
        limit=payload.limit,
        auto_submit=payload.auto_submit,
        tags=payload.tags,
    )
    if report.errors and report.metrics.total == 0:
        raise HTTPException(status_code=400, detail="; ".join(report.errors[:3]))
    return report.as_dict()


@router.get("/eval/runs")
async def list_eval_runs(
    limit: int = Query(default=20, ge=1, le=100),
    session: AsyncSession = Depends(get_session),
) -> dict[str, Any]:
    rows = (
        await session.execute(select(EvalRun).order_by(EvalRun.created_at.desc()).limit(limit))
    ).scalars().all()
    return {
        "runs": [
            {
                "id": r.id,
                "suite": r.suite,
                "agent_mode": r.agent_mode,
                "metrics": r.metrics_json,
                "created_at": r.created_at.isoformat() if r.created_at else None,
            }
            for r in rows
        ]
    }


@router.get("/eval/runs/{run_id}")
async def get_eval_run(run_id: str, session: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    run = await session.get(EvalRun, run_id)
    if run is None:
        raise HTTPException(status_code=404, detail=f"评测记录不存在: {run_id}")
    return {
        "id": run.id,
        "suite": run.suite,
        "agent_mode": run.agent_mode,
        "metrics": run.metrics_json,
        "created_at": run.created_at.isoformat() if run.created_at else None,
    }


@router.get("/eval/cases")
async def list_eval_cases(
    suite: str = Query(default="auditflow-v1"),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    session: AsyncSession = Depends(get_session),
) -> dict[str, Any]:
    rows = (
        await session.execute(
            select(EvalCase)
            .where(EvalCase.suite == suite)
            .order_by(EvalCase.id)
            .limit(limit)
            .offset(offset)
        )
    ).scalars().all()
    total = len(
        (await session.execute(select(EvalCase.id).where(EvalCase.suite == suite))).scalars().all()
    )
    return {
        "suite": suite,
        "total": total,
        "cases": [
            {
                "id": c.id,
                "category": (c.input_json or {}).get("category"),
                "amount": (c.input_json or {}).get("amount"),
                "description": (c.input_json or {}).get("description"),
                "expected": c.expected_json,
                "tags": c.tags,
            }
            for c in rows
        ],
    }


@router.get("/eval/attribution")
async def human_attribution(session: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    """人工改判原因汇总：按阶段分类统计，辅助定位字段/规则/检索/结论问题。"""
    rows = (
        await session.execute(
            select(Approval.action, Approval.reason_code, Approval.case_version)
        )
    ).all()
    by_reason: dict[str, int] = {}
    by_action: dict[str, int] = {}
    unreasoned = 0
    for action, reason, _version in rows:
        by_action[action] = by_action.get(action, 0) + 1
        if reason:
            by_reason[reason] = by_reason.get(reason, 0) + 1
        elif action != "approve":
            unreasoned += 1
    return {
        "total_reviews": len(rows),
        "by_action": by_action,
        "by_reason_code": by_reason,
        "unreasoned": unreasoned,
        "note": "reason_code 由审核员在改判时选择，用于区分字段错误、规则问题、检索错误与结论错误",
    }


@router.post("/eval/regression/{case_id}")
async def add_regression_case(
    case_id: str,
    session: AsyncSession = Depends(get_session),
) -> dict[str, Any]:
    """把已人工确认的案件加入回归集（固定独立验收集，避免与调优集混用）。"""
    case = await session.get(Case, case_id)
    if case is None:
        raise HTTPException(status_code=404, detail=f"案件不存在: {case_id}")
    docs = (
        await session.execute(
            select(Document).where(Document.case_id == case_id).order_by(Document.created_at)
        )
    ).scalars().all()
    if not docs:
        raise HTTPException(status_code=400, detail="案件没有材料，无法加入回归集")

    fixture_dir = PROJECT_ROOT / "data" / "fixtures" / f"regression_{case_id}"
    fixture_dir.mkdir(parents=True, exist_ok=True)
    storage = get_storage()
    document_specs: list[dict[str, Any]] = []
    for doc in docs:
        filename = Path(doc.storage_key).name
        try:
            content = await storage.get(doc.storage_key)
        except Exception as exc:  # noqa: BLE001
            raise HTTPException(status_code=500, detail=f"读取材料失败: {exc}") from exc
        (fixture_dir / filename).write_bytes(content)
        document_specs.append(
            {"filename": filename, "type": doc.type, "fixture_dir": fixture_dir.name}
        )

    approval = (
        await session.execute(
            select(Approval)
            .where(Approval.case_id == case_id)
            .order_by(Approval.created_at.desc())
        )
    ).scalars().first()
    decision = (
        await session.execute(
            select(Decision)
            .where(Decision.case_id == case_id, Decision.superseded == 0)
            .order_by(Decision.created_at.desc())
        )
    ).scalars().first()

    expected_decision = decision.decision if decision else "escalate"
    if approval is not None:
        expected_decision = {
            "approve": "approve",
            "request_info": "need_info",
            "reject": "escalate",
            "terminate": "escalate",
        }.get(approval.action, expected_decision)

    tags = ["regression", "human_confirmed"]
    if approval and approval.reason_code:
        tags.append(f"reason:{approval.reason_code}")

    eval_case = await session.get(EvalCase, f"reg_{case_id}")
    if eval_case is None:
        eval_case = EvalCase(id=f"reg_{case_id}", suite="regression", tags=tags)
        session.add(eval_case)
    eval_case.input_json = {
        "employee_id": case.employee_id,
        "category": case.category,
        "amount": float(case.amount or 0),
        "description": case.description or "",
        "documents": document_specs,
    }
    eval_case.expected_json = {
        "decision": expected_decision,
        "risk_level": case.risk_level or (decision.risk_level if decision else "medium"),
    }
    eval_case.tags = tags
    await session.commit()
    return {
        "case_id": case_id,
        "eval_case_id": eval_case.id,
        "suite": "regression",
        "expected": eval_case.expected_json,
        "tags": tags,
        "detail": "已加入独立回归集，可用于下一版本发布前的回归验证",
    }
