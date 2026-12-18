// src/router/index.jsx
import { lazy, Suspense } from 'react';
import { createBrowserRouter } from 'react-router-dom';
import { Box, CircularProgress } from '@mui/material';
import App from '../App';
import AuthGuard from '../components/common/AuthGuard';
import AdminGuard from '../components/common/AdminGuard';
import ProfilePage from '../pages/ProfilePage';
import Login from '../pages/Login';

// 布局/壳层与轻量页面保持 eager；重页面改为 React.lazy 实现路由级代码分割。
const Hotspots = lazy(() => import('../pages/Hotspots'));
const ArticleDetail = lazy(() => import('../pages/ArticleDetail'));
const WeChat = lazy(() => import('../pages/WeChat'));
const WeChatManage = lazy(() => import('../pages/WeChatManage'));
const Materials = lazy(() => import('../pages/Materials'));
const Sources = lazy(() => import('../pages/Sources'));
const RssAdmin = lazy(() => import('../pages/RssAdmin'));
const RssContent = lazy(() => import('../pages/RssContent'));
const Settings = lazy(() => import('../pages/Settings'));
const Keywords = lazy(() => import('../pages/Keywords'));
const AIConfig = lazy(() => import('../pages/AIConfig'));
const AgentConfig = lazy(() => import('../pages/AgentConfig'));
const ContentPolicy = lazy(() => import('../pages/ContentPolicy'));
const NotifyManagement = lazy(() => import('../pages/NotifyManagement'));
const Assistant = lazy(() => import('../pages/Assistant'));
const AIAnalysis = lazy(() => import('../pages/AIAnalysis'));
const UserManagement = lazy(() => import('../pages/UserManagement'));

// 统一的路由级加载占位（无障碍：role=status + aria-busy 通知屏幕阅读器）。
const routeFallback = (
  <Box
    role="status"
    aria-live="polite"
    aria-busy="true"
    sx={{
      display: 'flex',
      flexDirection: 'column',
      alignItems: 'center',
      justifyContent: 'center',
      gap: 2,
      py: 10,
      color: 'text.secondary',
    }}
  >
    <CircularProgress size={32} />
    <Box component="span" sx={{ fontSize: 14 }}>页面加载中…</Box>
  </Box>
);

// 用 Suspense 包裹懒加载的页面，统一加载态；保持 Auth/Admin 守卫在外层。
const lazyRoute = (Guard, Page) => (
  <Guard>
    <Suspense fallback={routeFallback}>
      <Page />
    </Suspense>
  </Guard>
);

const router = createBrowserRouter([
  {
    path: '/',
    element: <App />,
    children: [
      {
        index: true,
        element: lazyRoute(AuthGuard, Hotspots),
      },
      {
        path: 'hotspots',
        element: lazyRoute(AuthGuard, Hotspots),
      },
      {
        path: 'articles/:id',
        element: lazyRoute(AuthGuard, ArticleDetail),
      },
      {
        path: 'wechat',
        element: lazyRoute(AuthGuard, WeChat),
      },
      {
        path: 'wechat-manage',
        element: lazyRoute(AdminGuard, WeChatManage),
      },
      {
        path: 'materials',
        element: lazyRoute(AuthGuard, Materials),
      },
      {
        path: 'sources',
        element: lazyRoute(AdminGuard, Sources),
      },
      {
        path: 'rss-admin',
        element: lazyRoute(AdminGuard, RssAdmin),
      },
      {
        path: 'rss-content',
        element: lazyRoute(AuthGuard, RssContent),
      },
      {
        path: 'settings',
        element: lazyRoute(AdminGuard, Settings),
      },
      {
        path: 'ai-config',
        element: lazyRoute(AdminGuard, AIConfig),
      },
      {
        path: 'agent-config',
        element: lazyRoute(AdminGuard, AgentConfig),
      },
      {
        path: 'content',
        element: lazyRoute(AdminGuard, ContentPolicy),
      },
      {
        path: 'notify',
        element: lazyRoute(AdminGuard, NotifyManagement),
      },
      {
        path: 'keywords',
        element: lazyRoute(AdminGuard, Keywords),
      },
      {
        path: 'assistant',
        element: lazyRoute(AuthGuard, Assistant),
      },
      {
        path: 'ai-analysis',
        element: lazyRoute(AuthGuard, AIAnalysis),
      },
      {
        path: 'users',
        element: lazyRoute(AdminGuard, UserManagement),
      },
      {
        path: 'profile',
        element: lazyRoute(AuthGuard, ProfilePage),
      },
      {
        path: 'login',
        element: <Login />,
      },
    ],
  },
]);

export default router;
