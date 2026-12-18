/**
 * 路由守卫：已登录渲染子组件，未登录重定向登录页，加载中显示 Loading。
 * 替代 antd Spin（见 plan.md 反馈层统一）。
 */
import { Navigate } from 'react-router-dom';
import { Box, CircularProgress, Typography } from '@mui/material';
import { useAuth } from '../../contexts/AuthContext';

export default function AuthGuard({ children }) {
  const { isAuthenticated, isLoading } = useAuth();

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
        aria-label="正在验证登录状态"
      >
        <CircularProgress />
        <Typography color="text.secondary">正在验证登录状态...</Typography>
      </Box>
    );
  }

  if (!isAuthenticated) {
    return <Navigate to="/login" replace />;
  }

  return children;
}
