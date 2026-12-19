// 与后端 API 契约一一对应的类型定义

export type Role = 'employee' | 'manager' | 'reviewer' | 'exec' | 'chairman' | 'admin';

/** 职级：住宿与差旅分档校验使用 */
export type UserLevel = 'employee' | 'manager' | 'director' | 'vp';

/** 城市档位：一线城市与其他城市分档 */
export type CityTier = 'tier1' | 'other';

/** 当前登录账号（身份来自登录，不再由前端切换角色） */
export interface UserInfo {
  id: string;
  username: string;
  display_name: string;
  /** 联系电话（报销申请页展示） */
  phone?: string;
  role: Role;
  department_id: string | null;
  department_name: string;
  manager_id: string | null;
  /** 职级（老数据可能缺省） */
  level?: UserLevel | string;
  /** 城市档位（老数据可能缺省） */
  city_tier?: CityTier | string;
  active: number;
}

export interface LoginResult extends UserInfo {
  access_token: string;
  token_type: string;
  expires_in: number;
}

export interface AdminUserRow {
  id: string;
  username: string;
  display_name: string;
  email: string;
  role: Role;
  department_id: string | null;
  department_name: string;
  manager_id: string | null;
  manager_name: string;
  level: UserLevel | string;
  city_tier: CityTier | string;
  active: number;
}

export interface AdminDepartment {
  id: string;
  name: string;
  parent_id: string | null;
  manager_id: string | null;
  manager_name: string;
  active: number;
}

export interface AdminUsersResponse {
  users: AdminUserRow[];
  departments: AdminDepartment[];
}

/** 审批链单步（多级审批） */
export interface ApprovalStep {
  id: string;
  step_no: number;
  required_role: string;
  required_role_label: string;
  department_id: string | null;
  assignee_id: string | null;
  assignee_name: string;
  status: string;
  status_label: string;
  action: string | null;
  comment: string;
  approver_id: string | null;
  approver_name: string;
  case_version: number;
  submission_round: number;
  created_at: string | null;
  /** 应完成时间（按工作日计算） */
  due_at?: string | null;
  /** 超时升级时间，非空表示该节点已因超时升级 */
  escalated_at?: string | null;
  acted_at: string | null;
}


export type CaseCategory = 'travel' | 'meal' | 'office_supplies';

export type DeclaredDocumentType =
  | 'invoice'
  | 'receipt'
  | 'bank_statement'
  | 'approval_email';

export interface SystemInfo {
  model_provider: string;
  storage_backend: string;
  mock_erp_url: string;
  minio_bucket?: string;
  statuses: string[];
  terminal_statuses: string[];
  cases: {
    total: number;
    by_status: Record<string, number>;
  };
  policy_chunks: number;
  budgets: {
    agent_max_tool_calls: number;
    agent_max_replans: number;
    agent_max_steps: number;
    case_timeout_secs: number;
  };
  retrieval: {
    keyword_k: number;
    vector_k: number;
    fusion_k: number;
    rerank_k: number;
  };
  risk_thresholds: {
    low: number;
    high: number;
  };
}

export interface ModelHealth {
  provider: string;
  model: string;
  ok: boolean;
  note: string;
  prompt_version?: string;
}

export interface ErpHealth {
  ok: boolean;
  url: string;
}

/** 费用明细条目：项目名称 + 金额 */
export interface ExpenseItem {
  name: string;
  amount: number;
}

export interface CaseOut {
  id: string;
  /** 业务单号：前缀 + 日期 + 当日流水，如 BX20261219-0007 */
  case_no?: string;
  employee_id: string;
  /** 报销人姓名（详情接口返回，列表接口可能为空） */
  employee_name?: string;
  category: string;
  amount: number;
  description: string;
  /** 费用发生日期（YYYY-MM-DD） */
  expense_date?: string | null;
  /** 费用明细（逐条项目与金额） */
  expense_items?: ExpenseItem[] | null;
  /** 收款账户 */
  payee_account?: string;
  /** 开户行 */
  payee_bank?: string;
  /** 本次报销的联系电话（默认取账号电话） */
  contact_phone?: string;
  status: string;
  risk_level: string | null;
  state_version: number;
  content_version: number;
  submission_round: number;
  trace_id: string | null;
  created_at: string;
  updated_at: string;
}

export interface DocumentPage {
  page_no: number;
  ocr_text: string;
  image_key: string | null;
  image_url: string | null;
}

export interface DocumentField {
  id: string;
  field_name: string;
  field_label: string;
  value: string;
  raw_text?: string;
  normalized_value?: string;
  source?: string;
  revision?: number;
  confidence: number;
  page_no: number | null;
  bbox: unknown;
}

export interface CaseDocument {
  id: string;
  type: string;
  type_label: string;
  storage_key: string;
  sha256: string;
  page_count: number;
  round_no?: number;
  created_at: string;
  pages: DocumentPage[];
  fields: DocumentField[];
}

export interface ExtractedField {
  field_id?: string;
  value: string;
  normalized_value?: string;
  source?: string;
  revision?: number;
  confidence: number;
  label: string;
  document_id: string;
}

export interface EvidenceItem {
  id: string;
  source_type: string;
  source_id: string;
  page_no: number | null;
  bbox: unknown;
  quote: string;
  score: number;
}

export interface PolicyEvidence extends EvidenceItem {
  citation: string;
}

export interface CheckItem {
  id: string;
  rule_name: string;
  rule_version: string;
  status: string;
  severity: string;
  message: string;
  evidence_ids: string[];
  input_json: Record<string, unknown>;
  result_json: Record<string, unknown>;
  created_at: string;
}

export interface DecisionOut {
  id: string;
  decision: string;
  confidence: number;
  risk_level: string;
  reason: string;
  evidence_ids: string[];
  created_at: string;
}

export interface ApprovalOut {
  id: string;
  case_id?: string;
  reviewer_id: string;
  action: string;
  comment: string;
  case_version?: number;
  submission_round?: number;
  material_digest?: string;
  reason_code?: string | null;
  effective?: number;
  created_at: string;
}

export interface ErpTransaction {
  id: string;
  erp_id: string | null;
  status: string;
  idempotency_key: string;
  result_json: Record<string, unknown> | null;
}

export interface ExecutionTask {
  id: string;
  status: string;
  attempts: number;
  max_attempts: number;
  idempotency_key: string;
  case_version: number;
  last_error: string | null;
  result_json: Record<string, unknown> | null;
}

export interface FieldRevision {
  id: string;
  field_name: string;
  old_value: string;
  new_value: string;
  reason_code: string;
  comment: string;
  operator: string;
  case_version: number;
  created_at: string;
}

export interface CaseDetail extends CaseOut {
  documents: CaseDocument[];
  extracted_fields: Record<string, ExtractedField>;
  evidence: EvidenceItem[];
  policy_evidence: PolicyEvidence[];
  checks: CheckItem[];
  decision: DecisionOut | null;
  approvals: ApprovalOut[];
  approval_steps: ApprovalStep[];
  erp_transaction: ErpTransaction | null;
  execution_task: ExecutionTask | null;
  field_revisions: FieldRevision[];
  trace_url: string;
  allowed_events: string[];
  missing_documents: string[];
  /** 待补材料的具体缺口项（来自最近一次决策） */
  missing_items: string[];
  /** 已补充提交次数 */
  resubmit_count: number;
  /** 补充提交次数上限 */
  resubmit_limit: number;
  /** 当前是否还可补充提交 */
  can_resubmit: boolean;
  /** 异常状态（待补材料 / 需复核 / 处理失败）的原因说明 */
  status_reasons: string[];
}

export interface RunRequest {
  auto_submit: boolean;
  mode: string;
}

export interface RunDecision {
  decision?: string;
  risk_level?: string;
  confidence?: number;
  summary?: string;
  evidence_ids?: string[];
  failed_checks?: string[];
  missing_items?: string[];
  proposed_actions?: string[];
}

export interface RunResponse {
  case_id: string;
  status: string;
  detail: string;
  decision: RunDecision;
  risk_level: string;
  risk_score: number;
  agent_used: boolean;
  agent_triggers: string[];
  rule_failures: string[];
  verifier_status: string;
  verifier_reason: string;
  needs_approval: boolean;
  auto_submit_eligible: boolean;
  erp: Record<string, unknown> | null;
  transitions: string[];
  errors: string[];
}

export interface UploadDocumentResponse {
  document_id: string;
  document_type: string;
  page_count: number;
  ocr_backend: string;
  ocr_degraded: boolean;
  fields: Record<string, { value: string; confidence: number }>;
  missing_fields: string[];
  errors: string[];
  case_status: string;
}

export interface TraceEvent {
  id: string;
  trace_id: string;
  case_id: string;
  span_id: string | null;
  parent_span_id: string | null;
  event_type: string;
  actor: string | null;
  tool_name: string | null;
  model: string | null;
  prompt_version: string | null;
  duration_ms: number | null;
  error_code: string | null;
  payload_json: Record<string, unknown>;
  created_at: string;
}

export interface ReplayFieldValue {
  value: string | number;
  confidence: number;
}

export interface ReplayTimelineItem {
  seq: number;
  at: string | null;
  event_type: string;
  actor: string | null;
  duration_ms: number | null;
  summary: string;
  transition?: Record<string, unknown>;
  fields?: Record<string, ReplayFieldValue>;
  citations?: unknown;
  decision?: Record<string, unknown>;
}

export interface ReplayResponse {
  case_id: string;
  final_status: string;
  risk_level: string | null;
  event_count: number;
  timeline: ReplayTimelineItem[];
  note: string;
}

export interface ApprovalResult {
  case_id: string;
  action: string;
  status: string;
  detail: string;
  step_no?: number | null;
  next_step?: ApprovalStep | null;
  erp?: Record<string, unknown> | null;
  execution_task_id?: string | null;
  errors?: string[];
}

export interface FieldReviseResult {
  case_id: string;
  document_id: string;
  field_id: string;
  field_name: string;
  old_value: string;
  new_value: string;
  normalized_value: string;
  reason_code: string;
  content_version: number;
  case_status: string;
  detail: string;
}

export interface ReconcileResult {
  case_id: string;
  status: string;
  erp: Record<string, unknown> | null;
  errors: string[];
  transitions: string[];
}

export interface PolicySummary {
  policy_id: string;
  version: string;
  effective_date: string;
  expiry_date: string | null;
  chunk_count: number;
}

export interface EvalTagMetric {
  count: number;
  decision_accuracy: number;
  avg_tool_steps: number;
}

export interface EvalFailure {
  case_id: string;
  expected: string;
  actual: string;
  expected_risk: string;
  actual_risk: string;
  tags: string[];
  verifier: string;
  errors: string[];
  attribution: string;
}

export interface EvalFieldError {
  case_id: string;
  field: string;
  expected: unknown;
  actual: unknown;
  note?: string;
}

export interface EvalMetrics {
  total: number;
  decision_accuracy: number;
  risk_accuracy: number;
  error_auto_approve_rate: number;
  task_success_rate: number;
  human_takeover_rate: number;
  agent_usage_rate: number;
  avg_tool_steps: number;
  avg_latency_ms: number;
  p95_latency_ms: number;
  field_precision: number;
  field_recall: number;
  field_f1: number;
  policy_recall_at_5: number;
  evidence_coverage: number;
  evidence_precision: number;
  by_tag: Record<string, EvalTagMetric>;
  failures: EvalFailure[];
  field_errors: EvalFieldError[];
}

export interface EvalOutcome {
  case_id: string;
  expected: string;
  actual: string;
  expected_risk: string;
  actual_risk: string;
  status: string;
  agent_used: boolean;
  tool_calls: number;
  latency_ms: number;
  auto_submitted: boolean;
  verifier: string;
  tags: string[];
}

export interface EvalRunResponse {
  suite: string;
  mode: string;
  started_at: string;
  finished_at: string;
  duration_secs: number;
  metrics: EvalMetrics;
  outcomes: EvalOutcome[];
  errors: string[];
}

export interface EvalRunSummary {
  id: string;
  suite: string;
  agent_mode: string;
  metrics: EvalMetrics;
  created_at: string;
}

export interface EvalCaseItem {
  id: string;
  category: string | null;
  amount: number | null;
  description: string | null;
  expected: Record<string, unknown>;
  tags: string[];
}
