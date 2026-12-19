import { Button } from 'antd';
import { useNavigate } from 'react-router-dom';
import { CITY_TIER_LABELS, LEVEL_LABELS } from '../format';
import { ROLE_LABELS, useRole } from '../role';

/** 账号管理：查看当前账号资料与登录信息（资料由管理员维护） */
export function Account() {
  const { user, role, logout } = useRole();
  const navigate = useNavigate();
  const levelLabel = user?.level ? LEVEL_LABELS[user.level] ?? user.level : '未设置';
  const cityLabel = user?.city_tier ? CITY_TIER_LABELS[user.city_tier] ?? user.city_tier : '未设置';

  async function signOut() {
    await logout();
    navigate('/cases');
  }

  return (
    <div className="page">
      <header className="page-toolbar">
        <h1>账号管理</h1>
      </header>
      <section className="panel">
        <div className="panel__head">
          <div>
            <h3>账号资料</h3>
            <p className="panel__sub">账号与岗位由管理员统一维护</p>
          </div>
        </div>
        <div className="kv-stack">
          <div><span>姓名</span><strong>{user?.display_name || user?.username || '—'}</strong></div>
          <div><span>账号</span><code>{user?.username || '—'}</code></div>
          <div><span>角色</span><strong>{ROLE_LABELS[role]}</strong></div>
          <div><span>部门</span><strong>{user?.department_name || '未分配'}</strong></div>
          <div><span>职级</span><strong>{levelLabel}</strong></div>
          <div><span>城市档位</span><strong>{cityLabel}</strong></div>
          <div><span>直属主管</span><strong>{user?.manager_id || '未设置'}</strong></div>
          <div><span>账号状态</span><strong>{user?.active ? '正常' : '已停用'}</strong></div>
        </div>
        <p className="muted">如需修改密码、调整职级或部门，请联系管理员处理。</p>
        <div className="form__actions">
          <Button danger onClick={() => void signOut()}>退出登录</Button>
        </div>
      </section>
    </div>
  );
}
