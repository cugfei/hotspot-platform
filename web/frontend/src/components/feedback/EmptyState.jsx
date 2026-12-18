/**
 * 统一空态：图标 + 文案 + 可选操作按钮。替代 antd Empty。
 */
import { Box, Button, Typography } from '@mui/material';
import { InboxOutlined } from '@mui/icons-material';
import { useTheme } from '@mui/material/styles';

export default function EmptyState({
  title = '暂无数据',
  description,
  icon: Icon = InboxOutlined,
  actionLabel,
  onAction,
}) {
  const { brand } = useTheme();
  const primary = brand?.primary || '#C8102E';

  return (
    <Box
      sx={{
        display: 'flex',
        flexDirection: 'column',
        alignItems: 'center',
        gap: 2,
        py: 8,
        textAlign: 'center',
        color: 'text.secondary',
      }}
    >
      <Box
        sx={{
          width: 56,
          height: 56,
          borderRadius: '50%',
          display: 'grid',
          placeItems: 'center',
          background: `${primary}12`,
          color: primary,
        }}
      >
        <Icon />
      </Box>
      <Box>
        <Typography variant="h3" sx={{ color: 'text.primary' }}>
          {title}
        </Typography>
        {description && (
          <Typography color="text.secondary" sx={{ maxWidth: 420 }}>
            {description}
          </Typography>
        )}
      </Box>
      {onAction && (
        <Button variant="outlined" onClick={onAction} sx={{ borderRadius: 2 }}>
          {actionLabel}
        </Button>
      )}
    </Box>
  );
}
