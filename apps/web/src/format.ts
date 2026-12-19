// 展示层格式化工具：状态/分类/风险/动作的中文标签与时间、金额格式

// 员工侧只展示 5 种业务状态，技术状态统一归并为「审核中」
export const STATUS_LABELS: Record<string, string> = {
  CREATED: '审核中',
  INGESTED: '审核中',
  EXTRACTED: '审核中',
  EVIDENCE_READY: '审核中',
  VALIDATED: '审核中',
  DECIDED: '审核中',
  VERIFIED: '审核中',
  WAITING_APPROVAL: '审核中',
  EXECUTING: '审核中',
  ESCALATED: '审核中',
  COMPLETED: '已入账',
  NEEDS_INFO: '待补材料',
  FAILED: '处理失败',
  ROLLED_BACK: '处理失败',
  REJECTED: '已驳回',
};

/** 归入「审核中」的技术状态集合（筛选时按集合查询） */
export const APPROVING_STATUSES = [
  'CREATED',
  'INGESTED',
  'EXTRACTED',
  'EVIDENCE_READY',
  'VALIDATED',
  'DECIDED',
  'VERIFIED',
  'WAITING_APPROVAL',
  'EXECUTING',
  'ESCALATED',
] as const;

export type BusinessStatus = 'APPROVING' | 'NEEDS_INFO' | 'COMPLETED' | 'FAILED' | 'REJECTED';

/** 把后端技术状态归一为业务状态 */
export function businessStatus(status: string): BusinessStatus {
  if (status === 'NEEDS_INFO') return 'NEEDS_INFO';
  if (status === 'COMPLETED') return 'COMPLETED';
  if (status === 'REJECTED') return 'REJECTED';
  if (status === 'FAILED' || status === 'ROLLED_BACK') return 'FAILED';
  return 'APPROVING';
}

export const CATEGORY_LABELS: Record<string, string> = {
  travel: '差旅',
  meal: '餐饮',
  office_supplies: '办公用品',
};

export const RISK_LABELS: Record<string, string> = {
  low: '低风险',
  medium: '中风险',
  high: '高风险',
};

export const DECISION_LABELS: Record<string, string> = {
  approve: '通过',
  auto_approve: '自动通过',
  reject: '驳回',
  escalate: '升级人工',
  request_info: '要求补材料',
  needs_info: '需补充信息',
  modify_fields: '修改字段',
};

export const ACTION_LABELS: Record<string, string> = {
  approve: '批准并提交 ERP',
  reject: '驳回',
  request_info: '要求补材料',
  modify_fields: '修改字段后重跑',
  terminate: '终止',
};

export const CHECK_STATUS_LABELS: Record<string, string> = {
  passed: '通过',
  failed: '未通过',
  skipped: '跳过',
};

export const SEVERITY_LABELS: Record<string, string> = {
  none: '无',
  low: '低',
  medium: '中',
  high: '高',
  critical: '严重',
};

export const REASON_CODE_LABELS: Record<string, string> = {
  field_error: '字段抽取错误',
  rule_issue: '规则判断问题',
  retrieval_error: '制度检索错误',
  conclusion_error: '审核结论错误',
  other: '其他原因',
};

/** 把「案件状态 + ERP 事务 + 执行待办」翻译成入账口径，避免把 HTTP 成功当入账完成。 */
export function executionStatusLabel(
  caseStatus: string,
  erpStatus?: string | null,
  taskStatus?: string | null,
): string {
  const status = taskStatus || erpStatus || '';
  if (caseStatus === 'COMPLETED' && (status === 'confirmed' || !status)) return '入账已确认';
  if (status === 'confirmed') return '入账已确认';
  if (caseStatus === 'EXECUTING' || status === 'running' || status === 'pending') return '提交中';
  if (status === 'unknown' || status === 'submitted' || caseStatus === 'ESCALATED') return '状态待核对';
  if (status === 'failed' || status === 'manual') return '写入失败／待人工';
  if (caseStatus === 'ROLLED_BACK') return '已回滚';
  return '未提交';
}

export const RULE_LABELS: Record<string, string> = {
  invoice_required_fields: '发票必填字段',
  amount_matches_receipt: '发票与收据金额一致',
  amount_matches_bank: '发票与流水金额一致',
  date_in_range: '票据日期在行程内',
  duplicate_invoice: '重复报销检测',
  category_limit: '类别费用额度',
  vendor_check: '供应商白名单',
  approval_required: '审批有效性',
};

export const DOCUMENT_TYPE_LABELS: Record<string, string> = {
  invoice: '发票',
  receipt: '收据',
  bank_statement: '银行流水',
  approval_email: '审批邮件',
  unknown: '未知类型',
};

/** 职级：员工 / 主管 / 总监 / 副总及以上 */
export const LEVEL_LABELS: Record<string, string> = {
  employee: '员工',
  manager: '主管',
  director: '总监',
  vp: '副总及以上',
};

/** 城市档位：一线城市 / 其他城市 */
export const CITY_TIER_LABELS: Record<string, string> = {
  tier1: '一线城市',
  other: '其他城市',
};

export function statusLabel(status: string): string {
  return STATUS_LABELS[status] ?? status;
}

export function categoryLabel(category: string): string {
  return CATEGORY_LABELS[category] ?? category;
}

export function riskLabel(risk: string | null | undefined): string {
  if (!risk) return '未评估';
  return RISK_LABELS[risk] ?? risk;
}

export function decisionLabel(decision: string | undefined): string {
  if (!decision) return '—';
  return DECISION_LABELS[decision] ?? decision;
}

export function actionLabel(action: string): string {
  return ACTION_LABELS[action] ?? action;
}

export function ruleLabel(rule: string): string {
  return RULE_LABELS[rule] ?? rule;
}

export function checkStatusLabel(status: string): string {
  return CHECK_STATUS_LABELS[status] ?? status;
}

export function severityLabel(severity: string): string {
  return SEVERITY_LABELS[severity] ?? severity;
}

export function documentTypeLabel(type: string | null): string {
  if (!type) return DOCUMENT_TYPE_LABELS.unknown;
  return DOCUMENT_TYPE_LABELS[type] ?? type;
}

export function levelLabel(level: string | null | undefined): string {
  if (!level) return '—';
  return LEVEL_LABELS[level] ?? level;
}

export function cityTierLabel(tier: string | null | undefined): string {
  if (!tier) return '—';
  return CITY_TIER_LABELS[tier] ?? tier;
}

export function formatCurrency(amount: number): string {
  return new Intl.NumberFormat('zh-CN', {
    style: 'currency',
    currency: 'CNY',
    minimumFractionDigits: 2,
  }).format(amount);
}

export function formatDateTime(value: string | null | undefined): string {
  if (!value) return '—';
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return value;
  return date.toLocaleString('zh-CN', {
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
    hour12: false,
  });
}

export function formatClock(value: string | null | undefined): string {
  if (!value) return '—';
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return value;
  return date.toLocaleTimeString('zh-CN', { hour12: false });
}

/** 紧凑时间：MM-DD HH:mm（审批应完成时间等场景使用） */
export function formatMonthDayTime(value: string | null | undefined): string {
  if (!value) return '—';
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return value;
  const pad = (input: number) => String(input).padStart(2, '0');
  return `${pad(date.getMonth() + 1)}-${pad(date.getDate())} ${pad(date.getHours())}:${pad(date.getMinutes())}`;
}

export function formatPercent(value: number, digits = 1): string {
  if (!Number.isFinite(value)) return '—';
  return `${(value * 100).toFixed(digits)}%`;
}

export function formatDuration(ms: number | null | undefined): string {
  if (ms === null || ms === undefined) return '—';
  if (ms < 1000) return `${ms} ms`;
  return `${(ms / 1000).toFixed(2)} s`;
}

export function truncateMiddle(value: string, head = 8, tail = 6): string {
  if (value.length <= head + tail + 3) return value;
  return `${value.slice(0, head)}…${value.slice(-tail)}`;
}

export function formatAny(value: unknown): string {
  if (value === null || value === undefined) return '—';
  if (typeof value === 'string') return value;
  if (typeof value === 'number' || typeof value === 'boolean') return String(value);
  try {
    return JSON.stringify(value, null, 2);
  } catch {
    return String(value);
  }
}

export function shortJson(value: unknown): string {
  if (value === null || value === undefined) return '—';
  if (typeof value === 'string') return value;
  try {
    return JSON.stringify(value);
  } catch {
    return String(value);
  }
}
