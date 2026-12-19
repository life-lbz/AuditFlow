import { Alert, Button, Space, Table, Tabs } from 'antd';
import { useEffect, useState } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import { api, errorMessage } from '../api';
import { StatusBadge } from '../components/StatusBadge';
import { APPROVING_STATUSES, categoryLabel, formatCurrency, formatDateTime } from '../format';
import { useRole } from '../role';
import type { CaseOut } from '../types';

// 员工侧只保留 5 种业务状态（外加「全部」），技术状态归并到「审核中」
const STATUS_TABS = [
  { key: 'ALL', label: '全部' },
  { key: 'NEEDS_INFO', label: '待补材料' },
  { key: 'APPROVING', label: '审核中' },
  { key: 'COMPLETED', label: '已入账' },
  { key: 'FAILED', label: '处理失败' },
  { key: 'REJECTED', label: '已驳回' },
];

/** 业务状态 → 后端状态查询串（同组状态用逗号拼接） */
function statusQuery(status?: string): string | undefined {
  if (!status) return undefined;
  if (status === 'APPROVING') return APPROVING_STATUSES.join(',');
  if (status === 'FAILED') return 'FAILED,ROLLED_BACK';
  return status;
}

export function CaseList() {
  const { role, userId } = useRole();
  const navigate = useNavigate();
  const [rows, setRows] = useState<CaseOut[]>([]);
  const [status, setStatus] = useState<string>();
  const [page, setPage] = useState(1);
  const [hasNext, setHasNext] = useState(false);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [reload, setReload] = useState(0);
  const pageSize = 10;

  useEffect(() => {
    let active = true;
    setLoading(true);
    setError('');
    setRows([]);
    api.listCases({ status: statusQuery(status), offset: (page - 1) * pageSize, limit: pageSize + 1 })
      .then((items) => {
        if (!active) return;
        setRows(items.slice(0, pageSize));
        setHasNext(items.length > pageSize);
      })
      .catch((err: unknown) => { if (active) setError(errorMessage(err)); })
      .finally(() => { if (active) setLoading(false); });
    return () => { active = false; };
  }, [role, userId, status, page, reload]);

  return (
    <div className="page">
      <header className="page-toolbar">
        <h1>{role === 'employee' ? '我的报销' : '报销台账'}</h1>
      </header>
      <div className="status-tabs">
        <Tabs
          activeKey={status ?? 'ALL'}
          onChange={(key) => { setStatus(key === 'ALL' ? undefined : key); setPage(1); }}
          items={STATUS_TABS}
        />
        <Button onClick={() => setReload((value) => value + 1)} disabled={loading}>刷新</Button>
      </div>
      {error && <Alert type="error" showIcon message={error} />}
      <Table<CaseOut>
        rowKey="id"
        dataSource={rows}
        loading={loading}
        pagination={false}
        scroll={{ x: 700 }}
        locale={{ emptyText: '暂无报销记录' }}
        onRow={(record) => ({
          onClick: () => navigate(`/cases/${record.id}`),
          style: { cursor: 'pointer' },
        })}
        columns={[
          { title: '单号', render: (_, item) => <span className="num">{item.case_no || '—'}</span> },
          { title: '报销单', render: (_, item) => <Link to={`/cases/${item.id}`}>{item.description || categoryLabel(item.category)}</Link> },
          ...(role !== 'employee' ? [{ title: '报销人', dataIndex: 'employee_id' }] : []),
          { title: '类型', render: (_, item) => categoryLabel(item.category) },
          { title: '申请金额', align: 'right', render: (_, item) => formatCurrency(item.amount) },
          { title: '状态', render: (_, item) => <StatusBadge status={item.status} /> },
          { title: '提交时间', render: (_, item) => formatDateTime(item.created_at) },
        ]}
      />
      {(page > 1 || hasNext) && (
        <div className="page-footer">
          <Space>
            <Button disabled={loading || page === 1} onClick={() => setPage(page - 1)}>上一页</Button>
            <span>第 {page} 页</span>
            <Button disabled={loading || !hasNext} onClick={() => setPage(page + 1)}>下一页</Button>
          </Space>
        </div>
      )}
    </div>
  );
}
