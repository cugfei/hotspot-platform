/**
 * 统一错误态：图标 + 文案 + 可选重试按钮。替代各页分散的 Alert/Empty 错误处理。
 */
import { Box, Button, Typography } from '@mui/material';
import { ReportProblemOutlined } from '@mui/icons-material';
import { useTheme } from '@mui/material/styles';

export default function ErrorState({
  title = '加载失败',
  description,
  onRetry,
  retryText = '重试',
}) {
  const { brand } = useTheme();
  const cta = brand?.cta?.main || '#C2683F';

  return (
    <Box
      sx={{
        display: 'flex',
        flexDirection: 'column',
        alignItems: 'center',
        gap: 2,
        py: 8,
        textAlign: 'center',
      }}
      role="alert"
    >
      <Box
        sx={{
          width: 56,
          height: 56,
          borderRadius: '50%',
          display: 'grid',
          placeItems: 'center',
          background: `${cta}14`,
          color: cta,
        }}
      >
        <ReportProblemOutlined />
      </Box>
      <Box>
        <Typography variant="h3" sx={{ mb: 0.5 }}>
          {title}
        </Typography>
        {description && (
          <Typography color="text.secondary" sx={{ maxWidth: 420 }}>
            {description}
          </Typography>
        )}
      </Box>
      {onRetry && (
        <Button variant="contained" onClick={onRetry} sx={{ borderRadius: 2 }}>
          {retryText}
        </Button>
      )}
    </Box>
  );
}
