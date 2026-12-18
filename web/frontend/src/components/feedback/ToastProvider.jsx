/**
 * 统一全局提示（替代 antd message）。基于 MUI Snackbar + Alert 封装，单例队列、key 去重。
 * 用法：const toast = useToast(); toast.success('已保存');
 */
import { createContext, useCallback, useContext, useEffect, useMemo, useState } from 'react';
import { Alert, Snackbar, Stack } from '@mui/material';

const ToastContext = createContext(null);

function ToastItem({ toast, onClose }) {
  useEffect(() => {
    if (!toast.duration) return undefined;
    const t = setTimeout(onClose, toast.duration);
    return () => clearTimeout(t);
  }, [toast.duration, onClose]);

  return (
    <Snackbar
      open
      anchorOrigin={{ vertical: 'bottom', horizontal: 'center' }}
      sx={{ position: 'static', transform: 'none' }}
    >
      <Alert
        severity={toast.severity}
        variant="filled"
        onClose={onClose}
        sx={{ width: '100%', borderRadius: 2, boxShadow: 6, alignItems: 'center' }}
      >
        {toast.message}
      </Alert>
    </Snackbar>
  );
}

export function ToastProvider({ children, max = 4 }) {
  const [toasts, setToasts] = useState([]);

  const remove = useCallback((id) => {
    setToasts((list) => list.filter((x) => x.id !== id));
  }, []);

  const show = useCallback(
    (message, opts = {}) => {
      const id = `${Date.now()}-${Math.random().toString(36).slice(2, 7)}`;
      const severity = opts.severity || 'info';
      const duration = opts.duration ?? 2500;
      setToasts((list) => [...list, { id, message, severity, duration }].slice(-max));
      return id;
    },
    [max],
  );

  const api = useMemo(
    () => ({
      show,
      success: (m, o) => show(m, { ...o, severity: 'success' }),
      error: (m, o) => show(m, { ...o, severity: 'error' }),
      warning: (m, o) => show(m, { ...o, severity: 'warning' }),
      info: (m, o) => show(m, { ...o, severity: 'info' }),
    }),
    [show],
  );

  return (
    <ToastContext.Provider value={api}>
      {children}
      <Stack
        spacing={1}
        sx={{
          position: 'fixed',
          bottom: 24,
          left: '50%',
          transform: 'translateX(-50%)',
          zIndex: (t) => t.zIndex.snackbar + 1,
          width: 'min(92vw, 420px)',
        }}
      >
        {toasts.map((t) => (
          <ToastItem key={t.id} toast={t} onClose={() => remove(t.id)} />
        ))}
      </Stack>
    </ToastContext.Provider>
  );
}

export function useToast() {
  const ctx = useContext(ToastContext);
  if (!ctx) {
    // 容错：未包裹 Provider 时不报错
    return { show() {}, success() {}, error() {}, warning() {}, info() {} };
  }
  return ctx;
}

export default ToastProvider;
