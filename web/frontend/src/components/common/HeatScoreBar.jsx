/**
 * 热度分数条（绿→赭黄→砖红）。替代 CSS 类 + antd Tooltip，
 * 颜色取自 tokens.heatGradient，杜绝硬编码。
 */
import { Box, Tooltip, Typography, useTheme } from '@mui/material';

function scoreColor(grad, score) {
  if (score >= 80) return grad.high;
  if (score >= 50) return grad.mid;
  return grad.low;
}

export default function HeatScoreBar({ score = 0, showValue = true }) {
  const theme = useTheme();
  const grad = theme.brand.heatGradient(theme.palette.mode);
  const clamped = Math.min(100, Math.max(0, Number(score) || 0));
  const color = scoreColor(grad, clamped);

  return (
    <Box
      sx={{ display: 'inline-flex', alignItems: 'center', gap: 1, width: '100%', maxWidth: 160 }}
      role="meter"
      aria-valuenow={clamped}
      aria-valuemin={0}
      aria-valuemax={100}
      aria-label={`热度 ${clamped} 分`}
    >
      <Box
        sx={{
          flex: 1,
          height: 6,
          borderRadius: '999px',
          bgcolor: 'divider',
          overflow: 'hidden',
        }}
      >
        <Box
          sx={{
            width: `${clamped}%`,
            height: '100%',
            borderRadius: '999px',
            background: `linear-gradient(90deg, ${grad.low}, ${color})`,
            transition: 'width .3s cubic-bezier(0.4,0,0.2,1)',
          }}
        />
      </Box>
      {showValue && (
        <Tooltip title={`热度 ${clamped} 分`}>
          <Typography component="span" sx={{ fontSize: 13, fontWeight: 600, color }}>
            {clamped}
          </Typography>
        </Tooltip>
      )}
    </Box>
  );
}
