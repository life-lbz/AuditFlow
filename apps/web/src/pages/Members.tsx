import { Alert, Button, Select, Table, Tag } from 'antd';
import { useCallback, useEffect, useMemo, useState } from 'react';
import { api, errorMessage } from '../api';
import { CITY_TIER_LABELS, LEVEL_LABELS } from '../format';
import { ROLE_LABELS, useRole } from '../role';
import type { AdminDepartment, AdminUserRow, Role } from '../types';

const ASSIGNABLE_ROLES: Role[] = ['employee', 'manager', 'reviewer', 'exec', 'chairman', 'admin'];

const LEVEL_OPTIONS = Object.entries(LEVEL_LABELS).map(([value, label]) => ({ value, label }));
const CITY_TIER_OPTIONS = Object.entries(CITY_TIER_LABELS).map(([value, label]) => ({ value, label }));

interface Draft {
  role: Role;
  departmentId: string;
  managerId: string;
  level: string;
  cityTier: string;
}

/** 成员管理：管理员分配角色、职级、城市档位、部门与直属主管（角色不再由前端切换） */
export function Members() {
  const { userId } = useRole();
  const [users, setUsers] = useState<AdminUserRow[]>([]);
  const [departments, setDepartments] = useState<AdminDepartment[]>([]);
  const [drafts, setDrafts] = useState<Record<string, Draft>>({});
  const [loading, setLoading] = useState(true);
  const [savingId, setSavingId] = useState('');
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');

  const load = useCallback(async () => {
    setLoading(true);
    setError('');
    try {
      const data = await api.adminUsers();
      setUsers(data.users);
      setDepartments(data.departments);
      setDrafts(
        Object.fromEntries(
          data.users.map((user) => [
            user.id,
            {
              role: user.role,
              departmentId: user.department_id ?? '',
              managerId: user.manager_id ?? '',
              level: user.level || 'employee',
              cityTier: user.city_tier || 'other',
            },
          ]),
        ),
      );
    } catch (err: unknown) {
      setError(errorMessage(err));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  const departmentOptions = useMemo(
    () => departments.map((item) => ({ value: item.id, label: item.name })),
    [departments],
  );

  function draftOf(user: AdminUserRow): Draft {
    return (
      drafts[user.id] ?? {
        role: user.role,
        departmentId: user.department_id ?? '',
        managerId: user.manager_id ?? '',
        level: user.level || 'employee',
        cityTier: user.city_tier || 'other',
      }
    );
  }

  function patchDraft(user: AdminUserRow, patch: Partial<Draft>) {
    setDrafts((current) => ({
      ...current,
      [user.id]: { ...draftOf(user), ...patch },
    }));
  }

  async function save(user: AdminUserRow) {
    const draft = draftOf(user);
    setSavingId(user.id);
    setError('');
    setNotice('');
    try {
      await api.updateUser(user.id, {
        role: draft.role,
        department_id: draft.departmentId || null,
        manager_id: draft.managerId || null,
        level: draft.level,
        city_tier: draft.cityTier,
      });
      setNotice(`已保存 ${user.display_name || user.username} 的角色、职级与组织关系，下一次审批立即生效`);
      await load();
    } catch (err: unknown) {
      setError(errorMessage(err));
    } finally {
      setSavingId('');
    }
  }

  async function toggleActive(user: AdminUserRow) {
    setSavingId(user.id);
    setError('');
    try {
      await api.updateUser(user.id, { active: user.active !== 1 });
      await load();
    } catch (err: unknown) {
      setError(errorMessage(err));
    } finally {
      setSavingId('');
    }
  }

  return (
    <div className="page">
      <header className="page-toolbar">
        <h1>成员管理</h1>
        <Button onClick={() => void load()} disabled={loading}>
          刷新
        </Button>
      </header>
      <p className="muted">
        审批链按「部门主管 → 财务 → 分管副总（1 万以上）→ 总经理（5 万以上）→ 管理员终审」自动路由；
        职级与城市档位用于住宿、差旅分档校验，未配置主管的成员退化为财务单步审批。
      </p>

      {notice && <Alert type="success" showIcon message={notice} closable onClose={() => setNotice('')} />}
      {error && <Alert type="error" showIcon message={error} closable onClose={() => setError('')} />}

      <Table<AdminUserRow>
        rowKey="id"
        dataSource={users}
        loading={loading}
        pagination={false}
        scroll={{ x: 1180 }}
        locale={{ emptyText: '暂无成员，请先运行 python -m infra.seed.run users 初始化账号' }}
        columns={[
          {
            title: '成员',
            render: (_, user) => (
              <div>
                <div>{user.display_name || user.username}</div>
                <div className="muted">
                  {user.username}
                  {user.id === userId ? ' · 当前登录' : ''}
                </div>
              </div>
            ),
          },
          {
            title: '角色',
            width: 140,
            render: (_, user) => (
              <Select<Role>
                value={draftOf(user).role}
                options={ASSIGNABLE_ROLES.map((role) => ({ value: role, label: ROLE_LABELS[role] }))}
                onChange={(role) => patchDraft(user, { role })}
                style={{ width: 120 }}
              />
            ),
          },
          {
            title: '部门',
            width: 150,
            render: (_, user) => (
              <Select
                value={draftOf(user).departmentId}
                options={[{ value: '', label: '未分配' }, ...departmentOptions]}
                onChange={(departmentId) => patchDraft(user, { departmentId })}
                style={{ width: 130 }}
              />
            ),
          },
          {
            title: '职级',
            width: 150,
            render: (_, user) => (
              <Select
                value={draftOf(user).level}
                options={LEVEL_OPTIONS}
                onChange={(level) => patchDraft(user, { level })}
                style={{ width: 130 }}
              />
            ),
          },
          {
            title: '城市档位',
            width: 150,
            render: (_, user) => (
              <Select
                value={draftOf(user).cityTier}
                options={CITY_TIER_OPTIONS}
                onChange={(cityTier) => patchDraft(user, { cityTier })}
                style={{ width: 130 }}
              />
            ),
          },
          {
            title: '直属主管',
            width: 160,
            render: (_, user) => (
              <Select
                value={draftOf(user).managerId}
                options={[
                  { value: '', label: '无主管' },
                  ...users
                    .filter((item) => item.id !== user.id)
                    .map((item) => ({
                      value: item.id,
                      label: item.display_name || item.username,
                    })),
                ]}
                onChange={(managerId) => patchDraft(user, { managerId })}
                style={{ width: 140 }}
              />
            ),
          },
          {
            title: '状态',
            width: 90,
            render: (_, user) => (
              <Tag color={user.active === 1 ? 'green' : 'default'}>
                {user.active === 1 ? '启用' : '停用'}
              </Tag>
            ),
          },
          {
            title: '操作',
            width: 160,
            render: (_, user) => {
              const draft = draftOf(user);
              const changed =
                draft.role !== user.role ||
                draft.departmentId !== (user.department_id ?? '') ||
                draft.managerId !== (user.manager_id ?? '') ||
                draft.level !== (user.level || 'employee') ||
                draft.cityTier !== (user.city_tier || 'other');
              return (
                <div style={{ display: 'flex', gap: 8 }}>
                  <Button
                    size="small"
                    type="primary"
                    disabled={!changed || savingId === user.id}
                    loading={savingId === user.id}
                    onClick={() => void save(user)}
                  >
                    保存
                  </Button>
                  <Button
                    size="small"
                    disabled={savingId === user.id || user.id === userId}
                    onClick={() => void toggleActive(user)}
                  >
                    {user.active === 1 ? '停用' : '启用'}
                  </Button>
                </div>
              );
            },
          },
        ]}
      />
    </div>
  );
}
