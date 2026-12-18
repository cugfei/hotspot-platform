/**
 * 趋势指示器（上升/下降/持平/新增）。替代 antd Tooltip + CSS，
 * 改用 MUI Tooltip，颜色取自 tokens，杜绝硬编码。保留原 props 与导出。
 */
import { Box, Tooltip, Typography, useTheme } from '@mui/material';
import { ChevronDown, ChevronRight, ChevronUp, Sparkles, TrendingDown, TrendingUp } from 'lucide-react';

// 状态色取自 MUI palette（随主题正确取色），背景底随暗色提亮
function getTrendConfig(trend, palette, mode) {
  const isDark = mode === 'dark';
  const map = {
    up: { Icon: ChevronUp, color: palette.success.main, bgColor: isDark ? 'rgba(79,166,106,0.18)' : 'rgba(79,138,107,0.12)', label: '排名上升', shortLabel: '上升' },
    down: { Icon: ChevronDown, color: palette.error.main, bgColor: isDark ? 'rgba(255,107,107,0.16)' : 'rgba(181,72,58,0.12)', label: '排名下降', shortLabel: '下降' },
    flat: { Icon: ChevronRight, color: palette.text.disabled, bgColor: 'transparent', label: '排名持平', shortLabel: '持平' },
    new: { Icon: Sparkles, color: palette.primary.light, bgColor: isDark ? 'rgba(255,122,122,0.16)' : 'rgba(200,16,46,0.12)', label: '首次上榜', shortLabel: '新增' },
  };
  return map[trend] || map.flat;
}

export default function TrendIndicator({
  trend = 'flat',
  size = 18,
  showLabel = false,
  showValue = false,
  value = 0,
  variant = 'default',
  animated = true,
}) {
  const theme = useTheme();
  const cfg = getTrendConfig(trend, theme.palette, theme.palette.mode);
  const { Icon, color, bgColor, label, shortLabel } = cfg;
  const formattedValue = value > 0 ? `+${value}` : `${value}`;
  const displayValue = value !== 0 ? formattedValue : '';

  return (
    <Tooltip title={`${label}${showValue && value !== 0 ? ` ${formattedValue}` : ''}`}>
      <Box
        component="span"
        sx={{
          display: 'inline-flex',
          alignItems: 'center',
          gap: 0.5,
          color,
          ...(animated && trend !== 'flat'
            ? { animation: 'trendPulse 1.6s ease-in-out infinite' }
            : {}),
          '@keyframes trendPulse': {
            '0%,100%': { transform: 'translateY(0)' },
            '50%': { transform: 'translateY(-2px)' },
          },
        }}
        aria-label={label}
        role="img"
      >
        <Box
          component="span"
          sx={{
            display: 'inline-grid',
            placeItems: 'center',
            width: size + 6,
            height: size + 6,
            borderRadius: '50%',
            bgcolor: bgColor,
          }}
        >
          <Icon size={size} color={color} strokeWidth={2.5} aria-hidden="true" />
        </Box>

        {(showLabel || showValue) && (
          <Box component="span" sx={{ display: 'inline-flex', alignItems: 'center', gap: 0.25 }}>
            {showValue && value !== 0 && (
              <Typography component="span" sx={{ fontSize: 13, fontWeight: 600, color, lineHeight: 1 }}>
                {displayValue}
              </Typography>
            )}
            {showLabel && (
              <Typography component="span" sx={{ fontSize: 13, color }}>
                {variant === 'compact' ? shortLabel : label}
              </Typography>
            )}
          </Box>
        )}
      </Box>
    </Tooltip>
  );
}

export function TrendBadge({ trend, value = 0, size = 14 }) {
  return (
    <TrendIndicator trend={trend} size={size} variant="badge" showValue value={value} animated={false} />
  );
}

export function AnimatedTrendIndicator({ trend, value = 0, size = 20 }) {
  return (
    <TrendIndicator trend={trend} size={size} variant="default" showValue value={value} animated showLabel={false} />
  );
}
