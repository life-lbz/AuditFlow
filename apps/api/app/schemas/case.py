"""API 层 Pydantic Schemas。"""

from __future__ import annotations

from datetime import date, datetime
from typing import Any

from pydantic import BaseModel, Field

from packages.core.models import CaseStatus


class ExpenseItem(BaseModel):
    """费用明细条目：项目名称 + 金额。"""

    name: str = Field(default="", max_length=64)
    amount: float = Field(default=0, ge=0)


class CaseCreate(BaseModel):
    employee_id: str | None = Field(default=None, min_length=1, max_length=64)
    category: str = Field(pattern="^(travel|meal|office_supplies)$")
    amount: float = Field(gt=0, allow_inf_nan=False)
    description: str = ""
    # 费用发生日期与费用明细
    expense_date: date | None = None
    expense_items: list[ExpenseItem] = []
    # 收款账户与开户行
    payee_account: str = Field(default="", max_length=64)
    payee_bank: str = Field(default="", max_length=128)
    # 联系电话（默认取账号电话，可修改）
    contact_phone: str = Field(default="", max_length=32)


class CaseOut(BaseModel):
    id: str
    # 业务单号：前缀 + 日期 + 当日流水
    case_no: str = ""
    employee_id: str
    category: str
    amount: float
    description: str
    # 费用发生日期、费用明细、收款账户与开户行
    expense_date: date | None = None
    expense_items: list[ExpenseItem] | None = None
    payee_account: str = ""
    payee_bank: str = ""
    contact_phone: str = ""
    status: str
    risk_level: str | None
    state_version: int
    content_version: int = 1
    submission_round: int = 1
    trace_id: str | None
    created_at: datetime
    updated_at: datetime

    model_config = {"from_attributes": True}


class TraceEventOut(BaseModel):
    id: str
    trace_id: str
    case_id: str
    span_id: str | None = None
    parent_span_id: str | None = None
    event_type: str
    actor: str | None = None
    tool_name: str | None = None
    model: str | None = None
    prompt_version: str | None = None
    duration_ms: int | None = None
    error_code: str | None = None
    payload_json: dict = {}
    created_at: datetime

    model_config = {"from_attributes": True}


class ApprovalCreate(BaseModel):
    action: str = Field(pattern="^(approve|reject|request_info|modify_fields|terminate)$")
    comment: str = ""
    # 前端提交时携带的乐观锁版本：与当前不一致说明页面已过期，拒绝旧审批覆盖新版本
    expected_version: int | None = Field(default=None, ge=0)
    # 人工改判原因分类：字段错误 / 规则问题 / 检索错误 / 结论错误 / 其他
    reason_code: str | None = Field(
        default=None,
        pattern="^(field_error|rule_issue|retrieval_error|conclusion_error|other)$",
    )


class ApprovalOut(BaseModel):
    id: str
    case_id: str
    reviewer_id: str
    action: str
    comment: str
    case_version: int = 1
    submission_round: int = 1
    material_digest: str = ""
    reason_code: str | None = None
    effective: int = 1
    created_at: datetime

    model_config = {"from_attributes": True}


class ApprovalStepOut(BaseModel):
    """审批链单步（多级审批展示使用）。"""

    id: str
    step_no: int
    required_role: str
    required_role_label: str = ""
    department_id: str | None = None
    assignee_id: str | None = None
    assignee_name: str = ""
    status: str
    status_label: str = ""
    action: str | None = None
    comment: str = ""
    approver_id: str | None = None
    approver_name: str = ""
    case_version: int = 1
    submission_round: int = 1
    created_at: datetime | None = None
    acted_at: datetime | None = None
    due_at: datetime | None = None
    escalated_at: datetime | None = None


class FieldRevise(BaseModel):
    """关键字段人工修订请求。"""

    value: str = Field(min_length=1, max_length=512)
    reason_code: str = Field(
        default="field_error",
        pattern="^(field_error|rule_issue|retrieval_error|conclusion_error|other)$",
    )
    comment: str = ""


class RunRequest(BaseModel):
    """启动/重跑工作流。"""

    auto_submit: bool = Field(
        default=False,
        description="是否允许满足条件的低风险案件自动提交 ERP（否则停在人工确认）",
    )
    mode: str = Field(
        default="single_agent_verifier",
        pattern="^(fixed_workflow|single_agent|single_agent_verifier|single_agent_verifier_researcher)$",
        description="对照实验模式",
    )


class RunResponse(BaseModel):
    case_id: str
    status: str
    detail: str = ""
    decision: dict[str, Any] = {}
    risk_level: str = ""
    risk_score: float = 0.0
    agent_used: bool = False
    agent_triggers: list[str] = []
    rule_failures: list[str] = []
    verifier_status: str = ""
    verifier_reason: str = ""
    needs_approval: bool = False
    auto_submit_eligible: bool = False
    erp: dict[str, Any] | None = None
    transitions: list[str] = []
    errors: list[str] = []


class CaseDetail(CaseOut):
    """案件详情聚合。"""

    # 报销人姓名（由详情聚合回填，列表接口不返回）
    employee_name: str | None = None
    documents: list[dict[str, Any]] = []
    extracted_fields: dict[str, Any] = {}
    evidence: list[dict[str, Any]] = []
    policy_evidence: list[dict[str, Any]] = []
    checks: list[dict[str, Any]] = []
    decision: dict[str, Any] | None = None
    approvals: list[dict[str, Any]] = []
    approval_steps: list[dict[str, Any]] = []
    erp_transaction: dict[str, Any] | None = None
    execution_task: dict[str, Any] | None = None
    field_revisions: list[dict[str, Any]] = []
    trace_url: str = ""
    allowed_events: list[str] = []
    missing_documents: list[str] = []
    # 待补材料：具体缺口项、已补充次数与可补充上限
    missing_items: list[str] = []
    resubmit_count: int = 0
    resubmit_limit: int = 3
    can_resubmit: bool = False
    # 异常状态（待补材料 / 需复核 / 处理失败）的原因说明
    status_reasons: list[str] = []


class StatusInfo(BaseModel):
    statuses: list[str]
    terminal: list[str]


__all__ = [
    "ApprovalCreate",
    "ApprovalOut",
    "ApprovalStepOut",
    "CaseCreate",
    "CaseDetail",
    "CaseOut",
    "CaseStatus",
    "FieldRevise",
    "RunRequest",
    "RunResponse",
    "StatusInfo",
    "TraceEventOut",
]
