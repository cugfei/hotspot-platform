/**
 * AI 相关性分数指示器。替代 antd Tooltip/Progress + CSS，
 * 改用 MUI Tooltip + LinearProgress，颜色取自 tokens。保留原 props 与导出。
 */
import { Box, LinearProgress, Tooltip, Typography, useTheme } from '@mui/material';
import { Brain, Sparkles, Target, Zap } from 'lucide-react';

// 状态色取自 MUI palette，背景底随暗色提亮（暗底对比度 ≥ 4.5:1）
function getScoreConfig(score, palette, mode) {
  const isDark = mode === 'dark';
  if (score >= 80) return { color: palette.success.main, bgColor: isDark ? 'rgba(79,166,106,0.18)' : 'rgba(79,138,107,0.12)', icon: Zap, label: '高度相关', level: 'high', percentColor: palette.success.main };
  if (score >= 50) return { color: palette.warning.main, bgColor: isDark ? 'rgba(255,179,0,0.16)' : 'rgba(217,164,65,0.12)', icon: Target, label: '中等相关', level: 'medium', percentColor: palette.warning.main };
  if (score > 0) return { color: palette.text.disabled, bgColor: isDark ? 'rgba(191,159,156,0.16)' : 'rgba(138,147,139,0.12)', icon: Brain, label: '低度相关', level: 'low', percentColor: palette.text.disabled };
  return { color: palette.text.disabled, bgColor: 'transparent', icon: null, label: '无评分', level: 'none', percentColor: palette.text.disabled };
}

const sizeConfig = {
  small: { progressHeight: 4, fontSize: 11, iconSize: 12 },
  medium: { progressHeight: 6, fontSize: 12, iconSize: 14 },
  large: { progressHeight: 8, fontSize: 14, iconSize: 16 },
};

export default function AIScoreIndicator({
  score = 0,
  size = 'medium',
  showProgress = true,
  showLabel = true,
  showIcon = true,
}) {
  const theme = useTheme();
  const normalizedScore = Math.min(100, Math.max(0, score || 0));
  const config = getScoreConfig(normalizedScore, theme.palette, theme.palette.mode);
  const { icon: Icon } = config;
  const currentSize = sizeConfig[size] || sizeConfig.medium;

  return (
    <Tooltip title={`AI 相关性评分: ${normalizedScore}分 - ${config.label}`}>
      <Box
        sx={{ display: 'inline-flex', alignItems: 'center', gap: 0.75, color: config.color }}
        role="meter"
        aria-valuenow={normalizedScore}
        aria-valuemin={0}
        aria-valuemax={100}
        aria-label={`${config.label} (${normalizedScore}分)`}
      >
        {showIcon && Icon && (
          <Box
            component="span"
            sx={{
              display: 'inline-grid',
              placeItems: 'center',
              width: currentSize.iconSize + 6,
              height: currentSize.iconSize + 6,
              borderRadius: '50%',
              bgcolor: config.bgColor,
            }}
          >
            <Icon size={currentSize.iconSize} color={config.color} />
          </Box>
        )}

        {(showLabel || !showProgress) && (
          <Typography component="span" sx={{ fontSize: currentSize.fontSize, fontWeight: 600, color: config.color }}>
            {normalizedScore}
            <Box component="span" sx={{ ml: 0.25, opacity: 0.7, fontWeight: 400 }}>
              分
            </Box>
          </Typography>
        )}

        {showProgress && normalizedScore > 0 && (
          <LinearProgress
            variant="determinate"
            value={normalizedScore}
            sx={{
              width: 80,
              height: currentSize.progressHeight,
              borderRadius: '999px',
              bgcolor: 'divider',
              '& .MuiLinearProgress-bar': { bgcolor: config.percentColor, borderRadius: '999px' },
            }}
          />
        )}
      </Box>
    </Tooltip>
  );
}

export function AIScoreBadge({ score, size = 14 }) {
  const normalizedScore = Math.min(100, Math.max(0, score || 0));
  return (
    <AIScoreIndicator score={normalizedScore} size="small" showProgress={false} showLabel showIcon />
  );
}

export function HighRelevanceIndicator({ score }) {
  if ((score || 0) < 80) return null;
  const theme = useTheme();
  const isDark = theme.palette.mode === 'dark';
  return (
    <Tooltip title="高相关性内容">
      <Box
        component="span"
        sx={{
          display: 'inline-flex',
          alignItems: 'center',
          gap: 0.25,
          px: 0.75,
          py: 0.25,
          borderRadius: '999px',
          bgcolor: isDark ? 'rgba(79,166,106,0.18)' : 'rgba(79, 138, 107, 0.12)',
          color: theme.palette.success.main,
          fontSize: 12,
          fontWeight: 600,
        }}
      >
        <Sparkles size={12} color={theme.palette.success.main} />
        <span>AI 推荐</span>
      </Box>
    </Tooltip>
  );
}
