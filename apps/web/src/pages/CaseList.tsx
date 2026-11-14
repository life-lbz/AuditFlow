import { Alert, Button, Select, Space, Table } from 'antd';
import { useEffect, useState } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import { api, errorMessage } from '../api';
import { StatusBadge } from '../components/StatusBadge';
import { categoryLabel, formatCurrency, formatDateTime } from '../format';
import { useRole } from '../role';
import type { CaseOut } from '../types';

const STATUSES = [
  { value: 'WAITING_APPROVAL', label: '待审核' },
  { value: 'NEEDS_INFO', label: '待补材料' },
  { value: 'COMPLETED', label: '已入账' },
  { value: 'REJECTED', label: '已驳回' },
];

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
  const pageSize = 15;

  useEffect(() => {
    let active = true;
    setLoading(true);
    setError('');
    setRows([]);
    api.listCases({ status, offset: (page - 1) * pageSize, limit: pageSize + 1 })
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
        {role === 'employee' && (
          <Button type="primary" onClick={() => navigate('/cases/new')}>发起报销</Button>
        )}
      </header>
      <Space wrap>
        <Select
          aria-label="按状态筛选"
          placeholder="全部状态"
          options={STATUSES}
          allowClear
          value={status}
          onChange={(value) => { setStatus(value); setPage(1); }}
          style={{ width: 150 }}
        />
        <Button onClick={() => setReload((value) => value + 1)} disabled={loading}>刷新</Button>
      </Space>
      {error && <Alert type="error" showIcon message={error} />}
      <Table<CaseOut>
        rowKey="id"
        dataSource={rows}
        loading={loading}
        pagination={false}
        scroll={{ x: 700 }}
        locale={{ emptyText: '暂无报销记录' }}
        columns={[
          { title: '报销单', render: (_, item) => <Link to={`/cases/${item.id}`}>{item.description || categoryLabel(item.category)}</Link> },
          ...(role !== 'employee' ? [{ title: '报销人', dataIndex: 'employee_id' }] : []),
          { title: '类型', render: (_, item) => categoryLabel(item.category) },
          { title: '申请金额', align: 'right', render: (_, item) => formatCurrency(item.amount) },
          { title: '状态', render: (_, item) => <StatusBadge status={item.status} /> },
          { title: '提交时间', render: (_, item) => formatDateTime(item.created_at) },
        ]}
      />
      {(page > 1 || hasNext) && (
        <Space>
          <Button disabled={loading || page === 1} onClick={() => setPage(page - 1)}>上一页</Button>
          <span>第 {page} 页</span>
          <Button disabled={loading || !hasNext} onClick={() => setPage(page + 1)}>下一页</Button>
        </Space>
      )}
    </div>
  );
}
