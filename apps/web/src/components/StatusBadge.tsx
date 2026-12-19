import { statusLabel } from '../format';

const STATUS_TONES: Record<string, string> = {
  CREATED: 'blue',
  INGESTED: 'blue',
  EXTRACTED: 'blue',
  EVIDENCE_READY: 'blue',
  VALIDATED: 'blue',
  DECIDED: 'blue',
  VERIFIED: 'blue',
  WAITING_APPROVAL: 'blue',
  EXECUTING: 'blue',
  ESCALATED: 'blue',
  COMPLETED: 'green',
  NEEDS_INFO: 'orange',
  FAILED: 'red',
  ROLLED_BACK: 'red',
  REJECTED: 'red',
};

interface StatusBadgeProps {
  status: string;
  showDot?: boolean;
}

/** 案件状态徽章：按生命周期阶段分配颜色 */
export function StatusBadge({ status, showDot = true }: StatusBadgeProps) {
  const tone = STATUS_TONES[status] ?? 'slate';
  return (
    <span className={`badge badge--${tone}`} title={status}>
      {showDot && <span className="badge__dot" />}
      {statusLabel(status)}
    </span>
  );
}
