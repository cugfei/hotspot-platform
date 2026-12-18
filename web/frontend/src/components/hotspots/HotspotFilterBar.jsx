/**
 * 编辑风分段筛选条。替代裸 button + CSS：
 * - primaryItems 渲染为 MUI ToggleButtonGroup（分段控件，带计数徽章）
 * - secondaryItems 渲染为可换行的胶囊（Toggle Chip）
 * 保留 props 契约（primaryItems/secondaryItems/activeKey/onChange）。
 */
import { Box, Chip, ToggleButton, ToggleButtonGroup, Typography } from '@mui/material';

export default function HotspotFilterBar({ primaryItems = [], secondaryItems = [], activeKey, onChange }) {
  const hasSecondary = secondaryItems.length > 0;

  return (
    <Box sx={{ display: 'flex', flexWrap: 'wrap', gap: 2, alignItems: 'center', mb: 2 }}>
      {primaryItems.length > 0 && (
        <ToggleButtonGroup
          size="small"
          exclusive
          value={activeKey}
          onChange={(_, v) => v != null && onChange?.(v)}
          sx={{
            borderRadius: 2,
            border: '1px solid',
            borderColor: 'divider',
            p: 0.25,
            '& .MuiToggleButton-root': {
              border: 'none',
              borderRadius: '8px',
              px: 1.5,
              textTransform: 'none',
              gap: 0.5,
              // 显式锁定高度与盒模型，避免选中态（绿色填充）相对外框凸出
              height: 30,
              boxSizing: 'border-box',
              boxShadow: 'none',
              '& .MuiToggleButton-label': { lineHeight: 'normal', display: 'inline-flex', alignItems: 'center' },
              '&.Mui-selected': { bgcolor: 'primary.main', color: 'primary.contrastText', boxShadow: 'none', '&:hover': { bgcolor: 'primary.dark' } },
            },
          }}
          aria-label="筛选范围"
        >
          {primaryItems.map((it) => (
            <ToggleButton key={it.key} value={it.key} aria-label={it.label}>
              <span>{it.label}</span>
              {it.count != null && (
                <Chip
                  size="small"
                  label={it.count}
                  sx={{
                    height: 18,
                    minWidth: 18,
                    fontSize: 11,
                    bgcolor: 'rgba(255,255,255,0.25)',
                    color: 'inherit',
                    '& .MuiChip-label': { px: 0.5 },
                  }}
                />
              )}
            </ToggleButton>
          ))}
        </ToggleButtonGroup>
      )}

      {hasSecondary && (
        <Box sx={{ display: 'flex', flexWrap: 'wrap', gap: 1 }} role="tablist" aria-label="分组筛选">
          {secondaryItems.map((it) => {
            const active = activeKey === it.key;
            return (
              <Chip
                key={it.key}
                size="small"
                label={
                  <Box sx={{ display: 'inline-flex', alignItems: 'center', gap: 0.5 }}>
                    <span>{it.label}</span>
                    {it.count != null && <span>·{it.count}</span>}
                  </Box>
                }
                onClick={() => onChange?.(it.key)}
                role="tab"
                aria-selected={active}
                clickable
                color={active ? 'primary' : 'default'}
                variant={active ? 'filled' : 'outlined'}
                sx={{ borderRadius: '999px', fontWeight: 500, height: 30, py: 0, boxSizing: 'border-box' }}
              />
            );
          })}
        </Box>
      )}
    </Box>
  );
}
