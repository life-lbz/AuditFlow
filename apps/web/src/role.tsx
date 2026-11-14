// 角色上下文：全局维护员工/审核员/管理员身份，并同步到 API 请求头

import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useState,
  type ReactNode,
} from 'react';
import { api, setApiIdentity } from './api';
import type { Role } from './types';

export const ROLE_LABELS: Record<Role, string> = {
  employee: '员工',
  reviewer: '审核员',
  admin: '管理员',
};

export const ROLE_USER_IDS: Record<Role, string> = {
  employee: 'u_1002',
  reviewer: 'reviewer_demo',
  admin: 'admin_demo',
};

interface RoleContextValue {
  role: Role;
  userId: string;
  setRole: (role: Role) => void;
  authMode: 'loading' | 'dev' | 'token' | 'unavailable';
  signedIn: boolean;
  refreshIdentity: () => Promise<boolean>;
}

const RoleContext = createContext<RoleContextValue | null>(null);

function isRole(value: string | null): value is Role {
  return value === 'employee' || value === 'reviewer' || value === 'admin';
}

function readStoredRole(): Role {
  try {
    const stored = window.localStorage.getItem('auditflow.role');
    if (isRole(stored)) return stored;
  } catch {
    // 忽略隐私模式下的存储异常
  }
  return 'employee';
}

export function RoleProvider({ children }: { children: ReactNode }) {
  const [role, setRoleState] = useState<Role>(() => {
    const initial = readStoredRole();
    setApiIdentity(initial, ROLE_USER_IDS[initial]);
    return initial;
  });
  const [authMode, setAuthMode] = useState<RoleContextValue['authMode']>('loading');
  const [identity, setIdentity] = useState<{ role: Role; userId: string } | null>(null);

  const refreshIdentity = useCallback(async () => {
    try {
      const user = await api.currentUser();
      if (!isRole(user.role)) return false;
      setIdentity({ role: user.role, userId: user.user_id });
      return true;
    } catch {
      setIdentity(null);
      return false;
    }
  }, []);

  useEffect(() => {
    api.authMode().then(({ mode }) => {
      if (mode === 'dev') setAuthMode('dev');
      else {
        setAuthMode('token');
        void refreshIdentity();
      }
    }).catch(() => setAuthMode('unavailable'));
  }, [refreshIdentity]);

  const setRole = useCallback((next: Role) => {
    setRoleState(next);
    setApiIdentity(next, ROLE_USER_IDS[next]);
    try {
      window.localStorage.setItem('auditflow.role', next);
    } catch {
      // 忽略存储异常
    }
  }, []);

  const value = useMemo<RoleContextValue>(
    () => ({
      role: identity?.role ?? role,
      userId: identity?.userId ?? ROLE_USER_IDS[role],
      setRole,
      authMode,
      signedIn: authMode === 'dev' || identity !== null,
      refreshIdentity,
    }),
    [role, setRole, authMode, identity, refreshIdentity],
  );

  return <RoleContext.Provider value={value}>{children}</RoleContext.Provider>;
}

export function useRole(): RoleContextValue {
  const context = useContext(RoleContext);
  if (!context) throw new Error('useRole 必须在 RoleProvider 内使用');
  return context;
}
