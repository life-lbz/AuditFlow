"""AuditFlow 核心数据模型（SQLAlchemy 2.0 异步）。"""

from __future__ import annotations

import enum
from datetime import date, datetime, timezone

from sqlalchemy import JSON, Date, DateTime, Float, ForeignKey, Integer, String, Text
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship
from sqlalchemy.types import TypeDecorator

try:  # PostgreSQL 下使用 pgvector 原生向量类型
    from pgvector.sqlalchemy import Vector
except ImportError:  # 未安装扩展时退化为 JSON，保证 SQLite 测试可运行
    Vector = None  # type: ignore[assignment]

# bge-m3 输出 1024 维；更换向量模型时需要同步调整迁移中的列宽
EMBEDDING_DIM = 1024


class EmbeddingVector(TypeDecorator):
    """向量列：PostgreSQL 使用 pgvector 的 vector 类型，其他方言退化为 JSON。"""

    impl = JSON
    cache_ok = True

    def load_dialect_impl(self, dialect):  # noqa: ANN001 - SQLAlchemy 方言对象
        if dialect.name == "postgresql" and Vector is not None:
            return dialect.type_descriptor(Vector(EMBEDDING_DIM))
        return dialect.type_descriptor(JSON())



def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Base(DeclarativeBase):
    pass


class CaseStatus(str, enum.Enum):
    """案件状态（共 14 个状态）。"""

    CREATED = "CREATED"
    INGESTED = "INGESTED"
    EXTRACTED = "EXTRACTED"
    EVIDENCE_READY = "EVIDENCE_READY"
    VALIDATED = "VALIDATED"
    DECIDED = "DECIDED"
    VERIFIED = "VERIFIED"
    WAITING_APPROVAL = "WAITING_APPROVAL"
    EXECUTING = "EXECUTING"
    COMPLETED = "COMPLETED"
    NEEDS_INFO = "NEEDS_INFO"
    ESCALATED = "ESCALATED"
    FAILED = "FAILED"
    ROLLED_BACK = "ROLLED_BACK"
    # 驳回终结态：决策 reject 与审批「驳回」需要落地状态，
    # 原 14 状态表中缺失，这里补齐以保证流程闭环（不产生 ERP 副作用）。
    REJECTED = "REJECTED"


class RiskLevel(str, enum.Enum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"


class Case(Base):
    __tablename__ = "cases"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    # 业务单号：前缀 + 日期 + 当日流水，如 BX20261219-0007
    case_no: Mapped[str] = mapped_column(String(32), default="", index=True)
    employee_id: Mapped[str] = mapped_column(String(64), index=True)
    category: Mapped[str] = mapped_column(String(32))  # travel / meal / office_supplies
    amount: Mapped[float] = mapped_column(Float)
    description: Mapped[str] = mapped_column(Text, default="")
    # 费用发生日期与费用明细（逐条：项目名称 + 金额）
    expense_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    expense_items: Mapped[list | None] = mapped_column(JSON, nullable=True)
    # 收款账户信息（户名账户与开户行）
    payee_account: Mapped[str] = mapped_column(String(64), default="")
    payee_bank: Mapped[str] = mapped_column(String(128), default="")
    # 本次报销的联系电话（默认取账号电话，可在申请页修改）
    contact_phone: Mapped[str] = mapped_column(String(32), default="")
    status: Mapped[str] = mapped_column(String(32), default=CaseStatus.CREATED.value, index=True)
    risk_level: Mapped[str | None] = mapped_column(String(16), nullable=True)
    # 员工职级与城市档位快照（住宿分档、每日合计校验使用）
    employee_level: Mapped[str | None] = mapped_column(String(16), nullable=True)
    city_tier: Mapped[str | None] = mapped_column(String(16), nullable=True)
    # 提交时的部门快照：审批路由据此匹配部门主管，员工调岗后历史单据仍按当时组织处理
    department_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    # 乐观锁版本号（防止两个 Worker 同时推进同一案件）
    state_version: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    # 材料/字段内容版本：上传新材料或人工修订字段后递增，审批必须绑定该版本
    content_version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    # 送审轮次：退回补充材料后重新送审时递增，用于区分每轮结论
    submission_round: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    trace_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )

    documents: Mapped[list[Document]] = relationship(
        back_populates="case", cascade="all, delete-orphan", lazy="selectin"
    )


class Document(Base):
    __tablename__ = "documents"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    case_id: Mapped[str] = mapped_column(ForeignKey("cases.id"), index=True)
    type: Mapped[str] = mapped_column(String(32))  # invoice / receipt / bank_statement / approval_email / policy_pdf
    storage_key: Mapped[str] = mapped_column(String(256))
    sha256: Mapped[str] = mapped_column(String(64))
    page_count: Mapped[int] = mapped_column(Integer, default=1)
    # 材料所属送审轮次（退回补件后重新上传即为新轮次）
    round_no: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    case: Mapped[Case] = relationship(back_populates="documents")
    pages: Mapped[list[DocumentPage]] = relationship(
        back_populates="document",
        cascade="all, delete-orphan",
        lazy="selectin",
        order_by="DocumentPage.page_no",
    )
    extracted_fields: Mapped[list[ExtractedField]] = relationship(
        back_populates="document",
        cascade="all, delete-orphan",
        lazy="selectin",
    )


class DocumentPage(Base):
    __tablename__ = "document_pages"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    document_id: Mapped[str] = mapped_column(ForeignKey("documents.id"), index=True)
    page_no: Mapped[int] = mapped_column(Integer)
    ocr_text: Mapped[str] = mapped_column(Text, default="")
    image_key: Mapped[str | None] = mapped_column(String(256), nullable=True)

    document: Mapped[Document] = relationship(back_populates="pages")


class ExtractedField(Base):
    __tablename__ = "extracted_fields"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    document_id: Mapped[str] = mapped_column(ForeignKey("documents.id"), index=True)
    field_name: Mapped[str] = mapped_column(String(64))
    value: Mapped[str] = mapped_column(Text)
    confidence: Mapped[float] = mapped_column(Float, default=0.0)
    page_no: Mapped[int | None] = mapped_column(Integer, nullable=True)
    bbox: Mapped[list | None] = mapped_column(JSON, nullable=True)  # [x1, y1, x2, y2]
    # 模型原始输出文本与规范化值分开保留，便于人工核对与追溯
    raw_text: Mapped[str] = mapped_column(Text, default="")
    normalized_value: Mapped[str] = mapped_column(Text, default="")
    source: Mapped[str] = mapped_column(String(16), default="model")  # model / manual
    revision: Mapped[int] = mapped_column(Integer, default=0, nullable=False)

    document: Mapped[Document] = relationship(back_populates="extracted_fields")


class FieldRevision(Base):
    """字段人工修订记录（保留修改前后内容、原因与操作者）。"""

    __tablename__ = "field_revisions"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    case_id: Mapped[str] = mapped_column(ForeignKey("cases.id"), index=True)
    document_id: Mapped[str] = mapped_column(ForeignKey("documents.id"), index=True)
    field_id: Mapped[str] = mapped_column(ForeignKey("extracted_fields.id"), index=True)
    field_name: Mapped[str] = mapped_column(String(64))
    old_value: Mapped[str] = mapped_column(Text, default="")
    new_value: Mapped[str] = mapped_column(Text, default="")
    old_confidence: Mapped[float] = mapped_column(Float, default=0.0)
    reason_code: Mapped[str] = mapped_column(String(32), default="field_error")
    comment: Mapped[str] = mapped_column(Text, default="")
    operator: Mapped[str] = mapped_column(String(64), default="")
    case_version: Mapped[int] = mapped_column(Integer, default=1)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Evidence(Base):
    """证据（结论必须绑定证据）。"""

    __tablename__ = "evidence"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    case_id: Mapped[str] = mapped_column(ForeignKey("cases.id"), index=True)
    source_type: Mapped[str] = mapped_column(String(32))  # invoice / receipt / policy / bank_statement ...
    source_id: Mapped[str] = mapped_column(String(64))
    page_no: Mapped[int | None] = mapped_column(Integer, nullable=True)
    bbox: Mapped[list | None] = mapped_column(JSON, nullable=True)
    quote: Mapped[str] = mapped_column(Text, default="")
    score: Mapped[float] = mapped_column(Float, default=0.0)
    document_version: Mapped[str | None] = mapped_column(String(32), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class PolicyChunk(Base):
    """制度切片：embedding 保留 JSON 兼容，embedding_vec 供 pgvector 索引检索。"""

    __tablename__ = "policy_chunks"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    policy_id: Mapped[str] = mapped_column(String(64), index=True)
    version: Mapped[str] = mapped_column(String(32))
    section: Mapped[str] = mapped_column(String(64), default="")
    content: Mapped[str] = mapped_column(Text)
    embedding: Mapped[list | None] = mapped_column(JSON, nullable=True)
    # pgvector 列（PostgreSQL），SQLite 下自动退化为 JSON；用于 HNSW 近邻检索
    embedding_vec: Mapped[list | None] = mapped_column(EmbeddingVector, nullable=True)
    effective_date: Mapped[str | None] = mapped_column(String(10), nullable=True)
    expiry_date: Mapped[str | None] = mapped_column(String(10), nullable=True)
    # 适用范围：报销类型与部门（空表示通用）；业务日期 + 适用范围共同决定条款是否可用
    category: Mapped[str] = mapped_column(String(32), default="")
    department: Mapped[str] = mapped_column(String(64), default="")
    page_no: Mapped[int | None] = mapped_column(Integer, nullable=True)


class Check(Base):
    """规则检查结果。"""

    __tablename__ = "checks"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    case_id: Mapped[str] = mapped_column(ForeignKey("cases.id"), index=True)
    rule_name: Mapped[str] = mapped_column(String(64))
    rule_version: Mapped[str] = mapped_column(String(16), default="1.0")
    case_version: Mapped[int] = mapped_column(Integer, default=1)
    submission_round: Mapped[int] = mapped_column(Integer, default=1)
    status: Mapped[str] = mapped_column(String(16))  # passed / failed / skipped
    severity: Mapped[str | None] = mapped_column(String(16), nullable=True)
    input_json: Mapped[dict] = mapped_column(JSON, default=dict)
    result_json: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Decision(Base):
    __tablename__ = "decisions"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    case_id: Mapped[str] = mapped_column(ForeignKey("cases.id"), index=True)
    decision: Mapped[str] = mapped_column(String(16))  # approve / need_info / escalate / reject
    confidence: Mapped[float] = mapped_column(Float, default=0.0)
    risk_level: Mapped[str] = mapped_column(String(16), default=RiskLevel.MEDIUM.value)
    reason: Mapped[str] = mapped_column(Text, default="")
    evidence_ids: Mapped[list] = mapped_column(JSON, default=list)
    # 决策绑定当时的材料版本与送审轮次；新材料/字段修订后旧决策标记为失效
    case_version: Mapped[int] = mapped_column(Integer, default=1)
    submission_round: Mapped[int] = mapped_column(Integer, default=1)
    superseded: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Approval(Base):
    __tablename__ = "approvals"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    case_id: Mapped[str] = mapped_column(ForeignKey("cases.id"), index=True)
    reviewer_id: Mapped[str] = mapped_column(String(64))
    action: Mapped[str] = mapped_column(String(32))  # approve / reject / request_info / modify_fields / terminate
    comment: Mapped[str] = mapped_column(Text, default="")
    # 审批绑定案件版本、送审轮次与材料摘要；执行前校验仍然有效
    case_version: Mapped[int] = mapped_column(Integer, default=1)
    submission_round: Mapped[int] = mapped_column(Integer, default=1)
    material_digest: Mapped[str] = mapped_column(String(80), default="")
    # 人工改判原因：field_error / rule_issue / retrieval_error / conclusion_error / other
    reason_code: Mapped[str | None] = mapped_column(String(32), nullable=True)
    effective: Mapped[int] = mapped_column(Integer, default=1)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class ToolCall(Base):
    __tablename__ = "tool_calls"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    case_id: Mapped[str] = mapped_column(ForeignKey("cases.id"), index=True)
    tool_name: Mapped[str] = mapped_column(String(64))
    tool_version: Mapped[str] = mapped_column(String(16), default="1.0")
    arguments: Mapped[dict] = mapped_column(JSON, default=dict)
    result: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    status: Mapped[str] = mapped_column(String(16), default="pending")  # pending / ok / failed
    error_code: Mapped[str | None] = mapped_column(String(32), nullable=True)
    duration_ms: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class TraceEvent(Base):
    """Trace 事件。"""

    __tablename__ = "trace_events"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    trace_id: Mapped[str] = mapped_column(String(64), index=True)
    case_id: Mapped[str] = mapped_column(ForeignKey("cases.id"), index=True)
    span_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    parent_span_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    event_type: Mapped[str] = mapped_column(String(64), index=True)
    actor: Mapped[str | None] = mapped_column(String(64), nullable=True)
    model: Mapped[str | None] = mapped_column(String(64), nullable=True)
    model_version: Mapped[str | None] = mapped_column(String(64), nullable=True)
    prompt_version: Mapped[str | None] = mapped_column(String(64), nullable=True)
    tool_name: Mapped[str | None] = mapped_column(String(64), nullable=True)
    input_hash: Mapped[str | None] = mapped_column(String(80), nullable=True)
    output_hash: Mapped[str | None] = mapped_column(String(80), nullable=True)
    duration_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    error_code: Mapped[str | None] = mapped_column(String(32), nullable=True)
    payload_json: Mapped[dict] = mapped_column(JSON, default=dict)
    redacted: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class ErpTransaction(Base):
    """ERP 事务（幂等键唯一约束）。"""

    __tablename__ = "erp_transactions"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    case_id: Mapped[str] = mapped_column(ForeignKey("cases.id"), index=True)
    erp_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    status: Mapped[str] = mapped_column(String(32), default="pending")  # pending / submitted / confirmed / failed / compensated
    idempotency_key: Mapped[str] = mapped_column(String(80), unique=True, index=True)
    payload_hash: Mapped[str] = mapped_column(String(80))
    result_json: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )


class ExecutionTask(Base):
    """入账执行待办（事务发件箱的最小实现）。

    批准与待执行记录在同一事务提交，进程崩溃或 ERP 响应丢失后可按幂等键继续核对，
    避免「已批准但没有任何执行记录」的悬挂状态。
    """

    __tablename__ = "execution_tasks"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    case_id: Mapped[str] = mapped_column(ForeignKey("cases.id"), index=True)
    approval_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    idempotency_key: Mapped[str] = mapped_column(String(80), index=True)
    payload_json: Mapped[dict] = mapped_column(JSON, default=dict)
    # pending / running / confirmed / submitted / unknown / failed / manual
    status: Mapped[str] = mapped_column(String(16), default="pending")
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    max_attempts: Mapped[int] = mapped_column(Integer, default=3)
    case_version: Mapped[int] = mapped_column(Integer, default=1)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    result_json: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )


class Department(Base):
    """部门（组织关系的最小模型：支持上下级与部门主管）。"""

    __tablename__ = "departments"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    name: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    parent_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    # 部门主管（users.id），审批链第一级按此人路由
    manager_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    active: Mapped[int] = mapped_column(Integer, default=1)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class User(Base):
    """账号与组织归属。

    角色以数据库为准：管理员调整角色、停用账号后，旧 Token 立即按新状态生效。
    """

    __tablename__ = "users"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    username: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    display_name: Mapped[str] = mapped_column(String(64), default="")
    email: Mapped[str] = mapped_column(String(128), default="")
    # 联系电话：报销单申请页展示与联系报销人使用
    phone: Mapped[str] = mapped_column(String(32), default="")
    password_hash: Mapped[str] = mapped_column(String(256), default="")
    # employee / manager / reviewer / admin
    role: Mapped[str] = mapped_column(String(16), default="employee", index=True)
    department_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    # 直属主管（users.id），为空时审批链退化为财务单步
    manager_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    # 职级（employee / manager / director / vp）与城市档位（tier1 / other），用于住宿与差旅分档
    level: Mapped[str] = mapped_column(String(16), default="employee")
    city_tier: Mapped[str] = mapped_column(String(16), default="other")
    active: Mapped[int] = mapped_column(Integer, default=1)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )


class ApprovalStep(Base):
    """多级审批步骤（一次送审一轮审批链）。

    非最终步骤批准后案件仍停留在 WAITING_APPROVAL，仅最终步骤批准才触发入账。
    """

    __tablename__ = "approval_steps"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    case_id: Mapped[str] = mapped_column(ForeignKey("cases.id"), index=True)
    step_no: Mapped[int] = mapped_column(Integer, default=1)
    # manager / reviewer / admin
    required_role: Mapped[str] = mapped_column(String(16))
    department_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    # 指定处理人；为空表示按角色（+部门）匹配任意合格审批人
    assignee_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    # pending / approved / rejected / skipped
    status: Mapped[str] = mapped_column(String(16), default="pending", index=True)
    action: Mapped[str | None] = mapped_column(String(32), nullable=True)
    comment: Mapped[str] = mapped_column(Text, default="")
    approver_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    approver_name: Mapped[str] = mapped_column(String(64), default="")
    case_version: Mapped[int] = mapped_column(Integer, default=1)
    submission_round: Mapped[int] = mapped_column(Integer, default=1)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    # 应完成时间与超时升级时间（按工作日计算，由审批路由写入）
    due_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    escalated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    acted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class EvalCase(Base):
    __tablename__ = "eval_cases"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    suite: Mapped[str] = mapped_column(String(64), index=True)
    input_json: Mapped[dict] = mapped_column(JSON, default=dict)
    expected_json: Mapped[dict] = mapped_column(JSON, default=dict)
    tags: Mapped[list] = mapped_column(JSON, default=list)


class EvalRun(Base):
    __tablename__ = "eval_runs"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    suite: Mapped[str] = mapped_column(String(64))
    agent_mode: Mapped[str] = mapped_column(String(32), default="single_agent")
    metrics_json: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
