/**
 * 统一加载态：骨架屏（默认）或旋转指示器。替代各页分散的 Spin。
 */
import { Box, CircularProgress, Skeleton } from '@mui/material';

export default function LoadingState({
  variant = 'skeleton',
  rows = 6,
  height,
  label,
  sx,
}) {
  if (variant === 'spinner') {
    return (
      <Box sx={{ display: 'flex', justifyContent: 'center', py: 8 }} role="status" aria-label="加载中">
        <CircularProgress />
      </Box>
    );
  }

  return (
    <Box
      sx={{ display: 'flex', flexDirection: 'column', gap: 2, py: 2, ...sx }}
      role="status"
      aria-label="加载中"
    >
      {Array.from({ length: rows }).map((_, i) => (
        <Skeleton key={i} variant="rounded" height={height || 88} />
      ))}
      {label && (
        <Box sx={{ textAlign: 'center', color: 'text.secondary', fontSize: 13 }}>{label}</Box>
      )}
    </Box>
  );
}
