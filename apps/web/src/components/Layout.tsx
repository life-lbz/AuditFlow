import { Alert, Avatar, Button, ConfigProvider, Input, Layout as AntLayout, Spin, theme } from 'antd';
import zhCN from 'antd/locale/zh_CN';
import { useMemo, useState } from 'react';
import { Navigate, Outlet, useLocation, useNavigate } from 'react-router-dom';
import { errorMessage } from '../api';
import { ROLE_LABELS, useRole } from '../role';

type NavItem = { key: string; label: string };

/** 左侧导航：按角色列出可用模块（账号管理放在侧栏底部） */
function navItemsFor(role: string): NavItem[] {
  switch (role) {
    case 'manager':
      return [
        { key: '/cases', label: '部门报销' },
        { key: '/cases/new', label: '报销申请' },
        { key: '/review', label: '待我审批' },
      ];
    case 'reviewer':
    case 'exec':
    case 'chairman':
      return [
        { key: '/cases', label: '报销台账' },
        { key: '/review', label: '待我审批' },
      ];
    case 'admin':
      return [
        { key: '/cases', label: '报销台账' },
        { key: '/review', label: '待我审核' },
        { key: '/admin/users', label: '成员管理' },
        { key: '/eval', label: '评测工具' },
      ];
    default:
      return [
        { key: '/cases', label: '我的报销' },
        { key: '/cases/new', label: '报销申请' },
      ];
  }
}

/** 详情/轨迹页归属于案件列表，保证左侧导航高亮正确 */
function activeKeyFor(pathname: string): string {
  if (pathname.startsWith('/cases/') && pathname !== '/cases/new') return '/cases';
  return pathname;
}

/** 工作台外壳：登录、左侧导航与按角色隔离的路由 */
export function Layout() {
  const { role, user, authMode, signedIn, login } = useRole();
  const { pathname } = useLocation();
  const navigate = useNavigate();
  const [username, setUsername] = useState('');
  const [password, setPassword] = useState('');
  const [loginError, setLoginError] = useState('');
  const [checking, setChecking] = useState(false);

  const items = useMemo<NavItem[]>(() => navItemsFor(role), [role]);
  const selected = activeKeyFor(pathname);

  const canReview =
    role === 'manager' ||
    role === 'reviewer' ||
    role === 'exec' ||
    role === 'chairman' ||
    role === 'admin';
  const canCreate = role === 'employee' || role === 'manager';
  const blocked =
    (pathname.startsWith('/eval') && role !== 'admin') ||
    (pathname.startsWith('/admin') && role !== 'admin') ||
    (pathname === '/review' && !canReview) ||
    (pathname === '/cases/new' && !canCreate);

  const displayName = user?.display_name || user?.username || '未登录';
  const initial = displayName.slice(0, 1);

  async function signIn() {
    setChecking(true);
    setLoginError('');
    try {
      await login(username.trim(), password);
      setPassword('');
    } catch (error) {
      setLoginError(errorMessage(error));
    } finally {
      setChecking(false);
    }
  }

  return (
    <ConfigProvider
      locale={zhCN}
      theme={{
        algorithm: theme.defaultAlgorithm,
        token: { colorPrimary: '#245bb0', borderRadius: 6, colorBgLayout: '#f3f5f8' },
      }}
    >
      {authMode === 'loading' ? (
        <div className="workspace-login">
          <Spin tip="正在连接报销工作台">
            <div />
          </Spin>
        </div>
      ) : authMode === 'unavailable' ? (
        <div className="workspace-login">
          <Alert type="error" showIcon message="暂时无法连接报销工作台" />
          <Button onClick={() => window.location.reload()}>重新连接</Button>
        </div>
      ) : !signedIn ? (
        <form
          className="workspace-login panel"
          onSubmit={(event) => {
            event.preventDefault();
            void signIn();
          }}
        >
          <h1>登录报销工作台</h1>
          <p className="panel__sub">账号与角色由管理员分配，登录后按岗位显示可用功能</p>
          <label htmlFor="workspace-username">用户名/手机号</label>
          <Input
            id="workspace-username"
            autoComplete="username"
            value={username}
            onChange={(event) => setUsername(event.target.value)}
            placeholder="用户名/手机号"
          />
          <label htmlFor="workspace-password">密码</label>
          <Input.Password
            id="workspace-password"
            autoComplete="current-password"
            value={password}
            onChange={(event) => setPassword(event.target.value)}
          />
          {loginError && <Alert type="error" showIcon message={loginError} />}
          <Button
            type="primary"
            htmlType="submit"
            loading={checking}
            disabled={!username.trim() || !password}
          >
            登录
          </Button>
        </form>
      ) : (
        <AntLayout className="workspace">
          <header className="workspace-header">
            <span className="workspace-brand">
              <span className="workspace-brand__logo">AF</span>
              <span className="workspace-brand__text">
                AuditFlow
                <small>报销工作台</small>
              </span>
            </span>
            <div className="workspace-account">
              <span>
                {displayName} · {ROLE_LABELS[role]}
              </span>
            </div>
          </header>
          <AntLayout className="workspace-body">
            <AntLayout.Sider width={252} className="workspace-sider" theme="light">
              <div className="workspace-sider__user">
                <Avatar size={38} className="workspace-sider__avatar">{initial}</Avatar>
                <div className="workspace-sider__user-meta">
                  <strong>{displayName}</strong>
                  <span>
                    {ROLE_LABELS[role]}
                    {user?.department_name ? ` · ${user.department_name}` : ''}
                  </span>
                </div>
              </div>
              <nav className="workspace-sider__nav">
                {items.map((item) => (
                  <button
                    key={item.key}
                    type="button"
                    className={`workspace-nav-item${selected === item.key ? ' is-active' : ''}`}
                    onClick={() => navigate(item.key)}
                  >
                    {item.label}
                  </button>
                ))}
              </nav>
              <div className="workspace-sider__foot">
                <Button block onClick={() => navigate('/account')}>账号管理</Button>
              </div>
            </AntLayout.Sider>
            <AntLayout className="workspace-main">
              <AntLayout.Content className="workspace-content">
                {blocked ? <Navigate to="/cases" replace /> : <Outlet />}
              </AntLayout.Content>
            </AntLayout>
          </AntLayout>
        </AntLayout>
      )}
    </ConfigProvider>
  );
}
