import { Alert, Button, ConfigProvider, Input, Layout as AntLayout, Menu, Select, Spin, theme } from 'antd';
import zhCN from 'antd/locale/zh_CN';
import { useState } from 'react';
import { Navigate, Outlet, useLocation, useNavigate } from 'react-router-dom';
import { getAccessToken, setAccessToken } from '../api';
import { ROLE_LABELS, useRole } from '../role';
import type { Role } from '../types';

export function Layout() {
  const { role, userId, setRole, authMode, signedIn, refreshIdentity } = useRole();
  const { pathname } = useLocation();
  const navigate = useNavigate();
  const [token, setToken] = useState('');
  const [loginError, setLoginError] = useState(false);
  const [checking, setChecking] = useState(false);
  const employee = role === 'employee';
  const items = [
    { key: '/cases', label: employee ? '我的报销' : '报销台账' },
    ...(employee ? [{ key: '/cases/new', label: '发起报销' }] : [{ key: '/review', label: '待我审核' }]),
    ...(role === 'admin' && authMode === 'dev' ? [{ key: '/eval', label: '评测工具' }] : []),
  ];
  const selected = items.find((item) => item.key === pathname)?.key ?? '/cases';

  async function signIn() {
    setChecking(true);
    setAccessToken(token);
    const valid = await refreshIdentity();
    setChecking(false);
    setLoginError(!valid);
    if (valid) setToken('');
    else setAccessToken('');
  }

  return (
    <ConfigProvider locale={zhCN} theme={{
      algorithm: theme.defaultAlgorithm,
      token: { colorPrimary: '#245bb0', borderRadius: 6, colorBgLayout: '#f3f5f8' },
    }}>
      {authMode === 'loading' ? (
        <div className="workspace-login"><Spin tip="正在连接报销工作台"><div /></Spin></div>
      ) : authMode === 'unavailable' ? (
        <div className="workspace-login">
          <Alert type="error" showIcon message="暂时无法连接报销工作台" />
          <Button onClick={() => window.location.reload()}>重新连接</Button>
        </div>
      ) : !signedIn ? (
        <form className="workspace-login panel" onSubmit={(event) => { event.preventDefault(); void signIn(); }}>
          <h1>登录报销工作台</h1>
          <label htmlFor="workspace-token">访问令牌</label>
          <Input.Password id="workspace-token" value={token} onChange={(event) => setToken(event.target.value)} />
          {loginError && <Alert type="error" showIcon message="登录失败，请检查访问令牌是否有效。" />}
          <Button type="primary" htmlType="submit" loading={checking} disabled={!token.trim()}>登录</Button>
        </form>
      ) : (
        <AntLayout className="workspace">
          <header className="workspace-header">
            <span className="workspace-brand">AuditFlow <span>报销工作台</span></span>
            <div className="workspace-account">
              <span>{ROLE_LABELS[role]} · {userId}</span>
              {authMode === 'dev' ? (
                <Select<Role>
                  aria-label="本地演示身份"
                  value={role}
                  options={(Object.keys(ROLE_LABELS) as Role[]).map((value) => ({
                    value, label: `演示：${ROLE_LABELS[value]}`,
                  }))}
                  onChange={(value) => { setRole(value); navigate('/cases'); }}
                />
              ) : getAccessToken() && (
                <Button onClick={() => { setAccessToken(''); void refreshIdentity(); }}>退出登录</Button>
              )}
            </div>
          </header>
          <nav className="workspace-nav" aria-label="主导航">
            <Menu mode="horizontal" items={items} selectedKeys={[selected]} onClick={({ key }) => navigate(key)} />
          </nav>
          <AntLayout.Content className="workspace-content">
            {(pathname.startsWith('/eval') && (role !== 'admin' || authMode !== 'dev'))
              || (pathname === '/review' && employee)
              || (pathname === '/cases/new' && !employee)
              ? <Navigate to="/cases" replace /> : <Outlet />}
          </AntLayout.Content>
        </AntLayout>
      )}
    </ConfigProvider>
  );
}
