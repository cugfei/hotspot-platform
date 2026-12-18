/**
 * 平台标签（森系低饱和大地色）。替代 antd Tag，改用 MUI Chip，
 * 颜色取自 tokens.platformColors，杜绝硬编码。
 */
import { Chip, useTheme } from '@mui/material';

const LABELS = {
  weibo: '微博',
  zhihu: '知乎',
  toutiao: '今日头条',
  douyin: '抖音',
  bilibili: 'B站',
};

export default function PlatformTag({ platform, label, size = 'small' }) {
  const theme = useTheme();
  const mode = theme.palette.mode;
  const all = theme.brand.platformColors(mode);
  const key = (platform || '').toLowerCase();
  const palette = all[key] || { bg: 'rgba(255,122,122,0.14)', text: '#FF7A7A' };
  const text = label || LABELS[key] || platform;

  return (
    <Chip
      label={text}
      size={size}
      aria-label={`来源平台：${text}`}
      sx={{
        bgcolor: palette.bg,
        color: palette.text,
        fontWeight: 500,
        border: 'none',
        borderRadius: '999px',
        '& .MuiChip-label': { px: 1 },
      }}
    />
  );
}
