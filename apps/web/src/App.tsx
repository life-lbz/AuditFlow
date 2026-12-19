import { lazy, Suspense } from 'react';
import { BrowserRouter, Link, Navigate, Route, Routes } from 'react-router-dom';
import { Layout } from './components/Layout';
import { EmptyState } from './components/EmptyState';
import { RoleProvider } from './role';
import { CaseList } from './pages/CaseList';
import { Loading } from './components/Loading';

const CaseCreate = lazy(() => import('./pages/CaseCreate').then(({ CaseCreate }) => ({ default: CaseCreate })));
const CaseDetailPage = lazy(() => import('./pages/CaseDetail').then(({ CaseDetailPage }) => ({ default: CaseDetailPage })));
const Review = lazy(() => import('./pages/Review').then(({ Review }) => ({ default: Review })));
const Members = lazy(() => import('./pages/Members').then(({ Members }) => ({ default: Members })));
const TracePage = lazy(() => import('./pages/TracePage').then(({ TracePage }) => ({ default: TracePage })));
const EvalPanel = lazy(() => import('./pages/EvalPanel').then(({ EvalPanel }) => ({ default: EvalPanel })));
const Account = lazy(() => import('./pages/Account').then(({ Account }) => ({ default: Account })));

function NotFound() {
  return (
    <div className="panel">
      <EmptyState
        title="页面不存在"
        description="请检查地址是否正确，或返回案件列表继续操作。"
        action={
          <Link className="button button--primary" to="/cases">
            返回案件列表
          </Link>
        }
      />
    </div>
  );
}

/** 路由入口：所有业务页面共享 Layout 与角色上下文 */
export function App() {
  return (
    <RoleProvider>
      <BrowserRouter>
        <Suspense fallback={<Loading label="正在打开页面…" />}>
        <Routes>
          <Route element={<Layout />}>
            <Route index element={<Navigate to="/cases" replace />} />
            <Route path="/cases" element={<CaseList />} />
            <Route path="/cases/new" element={<CaseCreate />} />
            <Route path="/cases/:id" element={<CaseDetailPage />} />
            <Route path="/cases/:id/trace" element={<TracePage />} />
            <Route path="/review" element={<Review />} />
            <Route path="/admin/users" element={<Members />} />
            <Route path="/eval" element={<EvalPanel />} />
            <Route path="/account" element={<Account />} />
            <Route path="*" element={<NotFound />} />
          </Route>
        </Routes>
        </Suspense>
      </BrowserRouter>
    </RoleProvider>
  );
}
