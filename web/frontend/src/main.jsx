import { Component, StrictMode } from 'react';
import { createRoot } from 'react-dom/client';
import { ConfigProvider, App as AntApp } from 'antd';
import zhCN from 'antd/locale/zh_CN';
import { RouterProvider } from 'react-router-dom';
import { ThemeProvider } from '@mui/material/styles';
import { LocalizationProvider } from '@mui/x-date-pickers/LocalizationProvider';
import { AdapterDayjs } from '@mui/x-date-pickers/AdapterDayjs';
import { PreferencesProvider, usePreferences } from './contexts/PreferencesContext';
import { buildMuiTheme } from './theme/muiTheme';
import { buildAntdTheme } from './theme/antdTheme';
import { ToastProvider } from './components/feedback/ToastProvider';
import router from './router';
import './index.css';

// 单次刷新防循环标记（会话级，刷新后清除）
const CHUNK_RELOAD_KEY = '__chunk_reload__';

// chunk 加载失败兜底 UI：保持与 routeFallback 一致的简洁卡片风格，
// 不依赖主题上下文（错误边界位于 ThemeProvider 之外），使用内联样式保证可用。
function ChunkErrorFallback({ onRetry }) {
  return (
    <div
      style={{
        minHeight: '100vh',
        display: 'flex',
        flexDirection: 'column',
        alignItems: 'center',
        justifyContent: 'center',
        gap: 16,
        padding: 24,
        color: '#666',
        fontFamily: 'system-ui, -apple-system, "Segoe UI", Roboto, sans-serif',
        background: '#fafafa',
      }}
    >
      <div style={{ fontSize: 18, fontWeight: 600, color: '#222' }}>页面加载失败</div>
      <div style={{ fontSize: 14, textAlign: 'center', maxWidth: 360, lineHeight: 1.6 }}>
        资源加载中断（可能是部署更新导致旧页面引用失效）。请刷新页面以获取最新版本。
      </div>
      <button
        type="button"
        onClick={onRetry}
        style={{
          marginTop: 8,
          padding: '8px 20px',
          fontSize: 14,
          color: '#fff',
          background: '#1677ff',
          border: 'none',
          borderRadius: 6,
          cursor: 'pointer',
        }}
      >
        刷新重试
      </button>
    </div>
  );
}

// 捕获 React.lazy 动态 import() 失败（stale-chunk）：部署后浏览器仍引用已被删除的旧
// chunk 导致 404。首次命中时整页刷新一次拉取最新 index.html + chunk 完成自愈；若仍失败
// 则展示兜底 UI，避免刷新死循环。
class ChunkLoadErrorBoundary extends Component {
  constructor(props) {
    super(props);
    this.state = { hasError: false };
  }

  static getDerivedStateFromError() {
    return { hasError: true };
  }

  componentDidCatch(error) {
    const msg = error?.message || '';
    const isChunkError =
      /Failed to fetch dynamically imported module|Importing a module script failed|error loading dynamically imported module/i.test(
        msg,
      );
    if (isChunkError && !sessionStorage.getItem(CHUNK_RELOAD_KEY)) {
      sessionStorage.setItem(CHUNK_RELOAD_KEY, '1');
      window.location.reload(true);
    }
  }

  componentWillUnmount() {
    // 成功渲染后清除标记，使后续真实部署更新仍能触发自愈刷新
    sessionStorage.removeItem(CHUNK_RELOAD_KEY);
  }

  render() {
    if (this.state.hasError && !sessionStorage.getItem(CHUNK_RELOAD_KEY)) {
      return <ChunkErrorFallback onRetry={() => window.location.reload()} />;
    }
    return this.props.children;
  }
}

function ThemedApp() {
  const { isDark } = usePreferences();
  return (
    // MUI 主题上下文（亮/暗由 PreferencesContext 驱动）。antd ConfigProvider 保留在外层，
    // 迁移过渡期 antd 组件仍使用森系主题；后续模块迁移完成后将移除 antd 依赖。
    <ThemeProvider theme={buildMuiTheme(isDark ? 'dark' : 'light')}>
      <LocalizationProvider dateAdapter={AdapterDayjs} adapterLocale="zh-cn">
        <ConfigProvider theme={buildAntdTheme(isDark)} locale={zhCN}>
          <AntApp>
            <ToastProvider>
              <RouterProvider router={router} />
            </ToastProvider>
          </AntApp>
        </ConfigProvider>
      </LocalizationProvider>
    </ThemeProvider>
  );
}

createRoot(document.getElementById('root')).render(
  <StrictMode>
    <PreferencesProvider>
      <ChunkLoadErrorBoundary>
        <ThemedApp />
      </ChunkLoadErrorBoundary>
    </PreferencesProvider>
  </StrictMode>,
);
