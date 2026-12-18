/**
 * 页面页头（森系编辑风）。替代 antd Badge/Breadcrumb/Typography。
 * 统一：衬线大标题 + 描述 + 状态徽标 + 右侧操作区，建立信息层次。
 */
import { Box, Breadcrumbs, Chip, Link as MuiLink, Stack, Typography } from '@mui/material';
import { useTheme } from '@mui/material/styles';

export default function PageHeader({ title, description, breadcrumb, extra, tags }) {
  const theme = useTheme();
  const primary = theme.brand?.primary || '#C8102E';

  return (
    <header className="page-header">
      {breadcrumb?.length > 0 && (
        <Breadcrumbs
          aria-label="面包屑导航"
          sx={{ mb: 1, fontSize: 13, '& .MuiBreadcrumbs-separator': { mx: 0.5 } }}
        >
          {breadcrumb.map((item, i) => {
            const last = i === breadcrumb.length - 1;
            return last || !item.href ? (
              <Typography key={i} sx={{ fontSize: 13, color: 'text.secondary' }}>
                {item.title}
              </Typography>
            ) : (
              <MuiLink
                key={i}
                href={item.href}
                underline="hover"
                sx={{ fontSize: 13, color: 'text.secondary' }}
              >
                {item.title}
              </MuiLink>
            );
          })}
        </Breadcrumbs>
      )}

      <Box
        sx={{
          display: 'flex',
          flexWrap: 'wrap',
          gap: 2,
          alignItems: 'flex-end',
          justifyContent: 'space-between',
        }}
      >
        <Box sx={{ minWidth: 0 }}>
          <Stack direction="row" spacing={1} alignItems="center" flexWrap="wrap">
            <Typography variant="h2" component="h1" sx={{ m: 0, color: 'text.primary' }}>
              {title}
            </Typography>
            {tags}
          </Stack>
          {description && (
            <Typography
              variant="body2"
              sx={{ mt: 0.5, color: 'text.secondary', maxWidth: 720 }}
            >
              {description}
            </Typography>
          )}
        </Box>
        {extra && <Box sx={{ flexShrink: 0 }}>{extra}</Box>}
      </Box>
    </header>
  );
}

const STATUS_COLOR = {
  ok: 'success',
  warn: 'warning',
  default: 'default',
};

export function StatusBadge({ status = 'default', text }) {
  const color = STATUS_COLOR[status] || 'default';
  return (
    <Chip
      size="small"
      variant={color === 'default' ? 'outlined' : 'filled'}
      color={color}
      label={text}
      sx={{ fontWeight: 500, borderRadius: '999px' }}
    />
  );
}
