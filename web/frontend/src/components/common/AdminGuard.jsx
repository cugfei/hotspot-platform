/**
 * 管理员路由守卫：已登录+管理员渲染子组件；加载中显示 Loading；
 * 未登录重定向登录页；非管理员显示 403 结果页（MUI 实现，替代 antd Result）。
 */
import { Navigate } from 'react-router-dom';
import { Box, Button, CircularProgress, Typography } from '@mui/material';
import { ShieldAlert } from 'lucide-react';
import { useAuth } from '../../contexts/AuthContext';

export default function AdminGuard({ children }) {
  const { isAuthenticated, isLoading, isAdmin } = useAuth();

  if (isLoading) {
    return (
      <Box
        sx={{
          display: 'flex',
          flexDirection: 'column',
          alignItems: 'center',
          justifyContent: 'center',
          gap: 2,
          minHeight: '100vh',
        }}
        role="status"
        aria-label="正在验证权限"
      >
        <ShieldAlert size={48} color="#D9A441" aria-hidden="true" />
        <Typography color="text.secondary">正在验证权限...</Typography>
      </Box>
    );
  }

  if (!isAuthenticated) {
    return <Navigate to="/login" replace />;
  }

  if (!isAdmin) {
    return (
      <Box
        sx={{
          display: 'flex',
          flexDirection: 'column',
          alignItems: 'center',
          justifyContent: 'center',
          gap: 2,
          py: 12,
          textAlign: 'center',
        }}
        role="alert"
      >
        <ShieldAlert size={56} color="#B5483A" aria-hidden="true" />
        <Typography variant="h3">权限不足</Typography>
        <Typography color="text.secondary" sx={{ maxWidth: 420 }}>
          您没有权限访问此页面，该功能仅对管理员开放。
        </Typography>
        <Button variant="contained" onClick={() => window.history.back()} sx={{ borderRadius: 2 }}>
          返回上一页
        </Button>
      </Box>
    );
  }

  return children;
}
