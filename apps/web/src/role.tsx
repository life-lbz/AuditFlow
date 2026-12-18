// 登录与身份上下文：账号口令登录，角色由管理员在后台分配，前端不再提供角色切换

import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useState,
  type ReactNode,
} from 'react';
import { ApiError, api, getAccessToken, setAccessToken, setApiIdentity } from './api';
import type { Role, UserInfo } from './types';

export const ROLE_LABELS: Record<Role, string> = {
  employee: '员工',
  manager: '部门主管',
  reviewer: '财务',
  exec: '分管副总',
  chairman: '总经理',
  admin: '管理员',
};

interface RoleContextValue {
  role: Role;
  userId: string;
  user: UserInfo | null;
  authMode: 'loading' | 'dev' | 'token' | 'unavailable';
  signedIn: boolean;
  login: (username: string, password: string) => Promise<void>;
  logout: () => Promise<void>;
  refreshIdentity: () => Promise<boolean>;
}

const RoleContext = createContext<RoleContextValue | null>(null);

function isRole(value: string | null | undefined): value is Role {
  return (
    value === 'employee' ||
    value === 'manager' ||
    value === 'reviewer' ||
    value === 'exec' ||
    value === 'chairman' ||
    value === 'admin'
  );
}

export function RoleProvider({ children }: { children: ReactNode }) {
  const [user, setUser] = useState<UserInfo | null>(null);
  const [authMode, setAuthMode] = useState<RoleContextValue['authMode']>('loading');

  const applyUser = useCallback((next: UserInfo | null) => {
    setUser(next);
    if (next && isRole(next.role)) {
      setApiIdentity(next.role, next.id);
    } else {
      setApiIdentity('employee', '');
    }
  }, []);

  const refreshIdentity = useCallback(async () => {
    if (!getAccessToken()) {
      applyUser(null);
      return false;
    }
    try {
      const me = await api.currentUser();
      if (!isRole(me.role)) {
        applyUser(null);
        return false;
      }
      applyUser(me);
      return true;
    } catch (error) {
      if (error instanceof ApiError && error.status === 401) {
        setAccessToken('');
      }
      applyUser(null);
      return false;
    }
  }, [applyUser]);

  useEffect(() => {
    api
      .authMode()
      .then(async ({ mode }) => {
        setAuthMode(mode === 'dev' ? 'dev' : 'token');
        await refreshIdentity();
      })
      .catch(() => setAuthMode('unavailable'));
  }, [refreshIdentity]);

  const login = useCallback(
    async (username: string, password: string) => {
      const result = await api.login(username, password);
      setAccessToken(result.access_token);
      applyUser(result);
    },
    [applyUser],
  );

  const logout = useCallback(async () => {
    try {
      await api.logout();
    } catch {
      // 无状态 Token：即使请求失败也允许本地退出
    }
    setAccessToken('');
    applyUser(null);
  }, [applyUser]);

  const value = useMemo<RoleContextValue>(
    () => ({
      role: user?.role ?? 'employee',
      userId: user?.id ?? '',
      user,
      authMode,
      signedIn: user !== null,
      login,
      logout,
      refreshIdentity,
    }),
    [user, authMode, login, logout, refreshIdentity],
  );

  return <RoleContext.Provider value={value}>{children}</RoleContext.Provider>;
}

export function useRole(): RoleContextValue {
  const context = useContext(RoleContext);
  if (!context) throw new Error('useRole 必须在 RoleProvider 内使用');
  return context;
}
