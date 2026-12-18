"""审批路由：按组织关系、金额档位与制度审批矩阵生成多级审批链。

规则：
1. 审批矩阵按金额档位给出角色序列（默认：1 万以下主管+财务，1–5 万加分管副总，
   5–20 万加总经理，20 万以上再加管理员兜底）；
2. 部门主管优先取员工直属主管，其次部门主管，且不能是提交人本人；
3. 高风险案件即使金额较低也会加入财务复核；
4. 查不到员工组织信息（历史数据 / 自动化测试）时退化为单步财务复核。

审批时效：步骤创建时写入应完成时间（默认 2 个工作日），超时 3 个工作日自动升级。
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from packages.core.config import get_settings
from packages.core.models import ApprovalStep, Case, Department, User
from packages.core.tracing import new_id

STEP_LABELS: dict[str, str] = {
    "manager": "部门主管",
    "reviewer": "财务复核",
    "exec": "分管副总",
    "chairman": "总经理",
    "admin": "管理员终审",
}

PENDING = "pending"
APPROVED = "approved"
REJECTED = "rejected"
SKIPPED = "skipped"

# 默认审批矩阵：按制度金额档位给出角色序列
DEFAULT_APPROVAL_MATRIX: list[dict] = [
    {"max": 10000, "steps": ["manager", "reviewer"]},
    {"max": 50000, "steps": ["manager", "reviewer", "exec"]},
    {"max": 200000, "steps": ["manager", "reviewer", "exec", "chairman"]},
    {"max": None, "steps": ["manager", "reviewer", "exec", "chairman", "admin"]},
]


@dataclass(frozen=True)
class StepSpec:
    required_role: str
    assignee_id: str | None = None
    department_id: str | None = None


def _load_matrix() -> list[dict]:
    raw = (get_settings().approval_matrix_json or "").strip()
    if not raw:
        return DEFAULT_APPROVAL_MATRIX
    try:
        matrix = json.loads(raw)
    except json.JSONDecodeError:
        return DEFAULT_APPROVAL_MATRIX
    if not isinstance(matrix, list) or not matrix:
        return DEFAULT_APPROVAL_MATRIX
    normalized: list[dict] = []
    for item in matrix:
        if not isinstance(item, dict):
            continue
        steps = [str(s) for s in (item.get("steps") or []) if str(s) in STEP_LABELS]
        if not steps:
            continue
        limit = item.get("max")
        normalized.append({"max": float(limit) if limit is not None else None, "steps": steps})
    return normalized or DEFAULT_APPROVAL_MATRIX


def _roles_for_amount(amount: float, high_risk: bool) -> list[str]:
    matrix = _load_matrix()
    roles: list[str] = []
    for item in matrix:
        limit = item["max"]
        if limit is None or amount <= limit:
            roles = list(item["steps"])
            break
    if high_risk and "reviewer" not in roles:
        roles.insert(1 if roles and roles[0] == "manager" else 0, "reviewer")
    return roles


def _add_workdays(start: datetime, days: float) -> datetime:
    """按工作日推进（跳过周六周日），用于审批应完成时间。"""
    remaining = int(round(days))
    current = start
    while remaining > 0:
        current += timedelta(days=1)
        if current.weekday() < 5:
            remaining -= 1
    return current


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _as_aware(value: datetime) -> datetime:
    """SQLite 等后端可能返回无时区时间，统一按 UTC 处理后再比较。"""
    return value if value.tzinfo is not None else value.replace(tzinfo=timezone.utc)


def _workdays_between(start: datetime, end: datetime) -> int:
    """统计区间内的工作日数量。"""
    if end <= start:
        return 0
    days = 0
    cursor = start.date()
    while cursor < end.date():
        cursor += timedelta(days=1)
        if cursor.weekday() < 5:
            days += 1
    return days


async def _load_employee(session: AsyncSession, case: Case) -> User | None:
    if not case.employee_id:
        return None
    return await session.get(User, case.employee_id)


async def _resolve_department_manager(
    session: AsyncSession, employee: User, department_id: str | None
) -> str | None:
    """直属主管优先；未配置时回退到部门主管。"""
    if employee.manager_id:
        return employee.manager_id
    if department_id:
        department = await session.get(Department, department_id)
        if department is not None and department.manager_id:
            return department.manager_id
    return None


async def resolve_steps(session: AsyncSession, case: Case) -> list[StepSpec]:
    """推导一次送审应经过的审批步骤（纯计算，不写库）。"""
    settings = get_settings()
    employee = await _load_employee(session, case)
    department_id = case.department_id or (employee.department_id if employee else None)

    if employee is None:
        # 无组织数据（历史单据 / 自动化测试）：退化为单步财务复核，保持旧行为
        return [StepSpec(required_role="reviewer", department_id=None)]

    amount = float(case.amount or 0.0)
    high_risk = (case.risk_level or "") == "high"
    roles = _roles_for_amount(amount, high_risk)

    manager_id = await _resolve_department_manager(session, employee, department_id)
    manager_user = await session.get(User, manager_id) if manager_id else None
    manager_ok = bool(
        manager_id
        and manager_id != employee.id
        and manager_user is not None
        and manager_user.active
    )

    specs: list[StepSpec] = []
    for role in roles:
        if role == "manager":
            if not manager_ok:
                continue
            actual_role = manager_user.role if manager_user.role in {"manager", "admin"} else "manager"
            specs.append(
                StepSpec(
                    required_role=actual_role,
                    assignee_id=manager_user.id,
                    department_id=department_id,
                )
            )
            continue
        specs.append(StepSpec(required_role=role, department_id=None))

    if not specs:
        # 矩阵不含可用角色时兜底财务复核，保证案件可推进
        specs = [StepSpec(required_role="reviewer", department_id=None)]
    return specs


def _same_round(step: ApprovalStep, case: Case) -> bool:
    return (
        step.case_version == case.content_version
        and step.submission_round == case.submission_round
    )


async def load_round_steps(
    session: AsyncSession, case: Case
) -> list[ApprovalStep]:
    """读取当前材料版本 / 送审轮次的审批步骤。"""
    rows = (
        await session.execute(
            select(ApprovalStep)
            .where(ApprovalStep.case_id == case.id)
            .order_by(ApprovalStep.step_no)
        )
    ).scalars().all()
    return [row for row in rows if _same_round(row, case)]


async def ensure_steps(session: AsyncSession, case: Case) -> list[ApprovalStep]:
    """幂等生成当前轮次的审批步骤，并写入应完成时间。"""
    existing = await load_round_steps(session, case)
    if existing:
        return existing
    settings = get_settings()
    specs = await resolve_steps(session, case)
    now = _utcnow()
    rows: list[ApprovalStep] = []
    for index, spec in enumerate(specs, start=1):
        row = ApprovalStep(
            id=new_id("step"),
            case_id=case.id,
            step_no=index,
            required_role=spec.required_role,
            department_id=spec.department_id,
            assignee_id=spec.assignee_id,
            status=PENDING,
            case_version=case.content_version,
            submission_round=case.submission_round,
            due_at=_add_workdays(now, settings.approval_due_workdays),
        )
        session.add(row)
        rows.append(row)
    await session.flush()
    return rows


async def current_step(session: AsyncSession, case: Case) -> ApprovalStep | None:
    """当前待处理步骤（没有待处理步骤说明审批链已走完或尚未生成）。"""
    rows = await load_round_steps(session, case)
    for row in rows:
        if row.status == PENDING:
            return row
    return None


async def escalate_if_overdue(session: AsyncSession, case: Case) -> ApprovalStep | None:
    """当前步骤超时未处理时升级到下一级；已是最后一级则追加管理员兜底步骤。

    返回升级后的当前步骤（未升级时返回原步骤）。
    """
    step = await current_step(session, case)
    if step is None or step.escalated_at is not None:
        return step
    settings = get_settings()
    now = _utcnow()
    started = _as_aware(step.created_at or now)
    rows = await load_round_steps(session, case)
    # 前序步骤的处理/升级时间才是本步骤真正可被处理的时间：
    # 否则整条链同时超时会被一次扫描全部跳过，财务/副总节点被白白跳过
    previous = [
        r for r in rows
        if r.step_no < step.step_no and (r.acted_at or r.escalated_at)
    ]
    if previous:
        started = max(
            started,
            max(_as_aware(r.acted_at or r.escalated_at) for r in previous),
        )
    if _workdays_between(started, _as_aware(now)) < int(settings.approval_escalate_workdays or 3):
        return step

    later = [r for r in rows if r.status == PENDING and r.step_no > step.step_no]
    step.status = SKIPPED
    step.escalated_at = now
    step.comment = f"{step.comment}\n[超时升级] 超过 {settings.approval_escalate_workdays:g} 个工作日未处理".strip()
    if not later:
        max_no = max((r.step_no for r in rows), default=0)
        session.add(
            ApprovalStep(
                id=new_id("step"),
                case_id=case.id,
                step_no=max_no + 1,
                required_role="admin",
                status=PENDING,
                case_version=case.content_version,
                submission_round=case.submission_round,
                due_at=_add_workdays(now, settings.approval_due_workdays),
                comment=f"[超时升级] 由第 {step.step_no} 级升级",
            )
        )
    await session.flush()
    current = await current_step(session, case)
    if current is not None:
        # 后继步骤的时效应从升级时刻重新起算，展示的应完成时间同步顺延
        expected_due = _add_workdays(now, settings.approval_due_workdays)
        if current.due_at is None or _as_aware(current.due_at) < expected_due:
            current.due_at = expected_due
    await session.flush()
    return current


async def invalidate_pending_steps(
    session: AsyncSession, case: Case, *, reason: str
) -> int:
    """作废当前轮次未处理步骤（补件、字段修订、驳回后重新送审时使用）。"""
    rows = await load_round_steps(session, case)
    affected = 0
    for row in rows:
        if row.status == PENDING:
            row.status = SKIPPED
            row.comment = f"{row.comment}\n[作废] {reason}".strip()
            affected += 1
    if affected:
        await session.flush()
    return affected


def step_matches(
    step: ApprovalStep,
    *,
    role: str,
    user_id: str,
    department_id: str | None = None,
) -> bool:
    """判断当前登录人是否可处理该步骤。

    管理员可兜底处理任意步骤；其余角色必须匹配步骤要求的角色，
    指定处理人时必须本人，部门步骤要求同部门。
    """
    if role == "admin":
        return True
    if role != step.required_role:
        return False
    if step.assignee_id:
        return step.assignee_id == user_id
    if step.required_role == "manager" and step.department_id:
        return department_id == step.department_id
    return True
