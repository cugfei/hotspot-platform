/**
 * 热榜卡片（森系编辑风）。替代 antd Card/Button/Tooltip/Typography + CSS，
 * 改用 MUI Card(article) + Tooltip + Button + sx，保留微交互与焦点态。
 */
import { Box, Button, Card, Chip, Stack, Tooltip, Typography } from '@mui/material';
import { Copy, ExternalLink, Heart } from 'lucide-react';
import HeatScoreBar from '../common/HeatScoreBar';
import PlatformTag from '../common/PlatformTag';
import TrendIndicator, { AnimatedTrendIndicator } from '../common/TrendIndicator';
import AIScoreIndicator, { HighRelevanceIndicator } from '../common/AIScoreIndicator';
import { useCopyToClipboard } from '../../hooks/useEnhancedInteractions';
import { useTheme } from '@mui/material/styles';

export default function HotspotCard({ item, index, relevanceScore, aiSummary, aiTagLabel, onNavigate, onFavorite }) {
  const theme = useTheme();
  const favorited = item.favorited || false;
  const { copied, copying, copy } = useCopyToClipboard({
    successMessage: `已复制: ${item.title?.slice(0, 20)}...`,
  });

  const handleCopy = (e) => {
    e.stopPropagation();
    copy(item);
  };

  const handleFavorite = (e) => {
    e.stopPropagation();
    onFavorite?.(item, favorited, e);
  };

  const trendValue = item.rank_change ?? item.trend_value ?? 0;

  return (
    <Card
      component="article"
      variant="outlined"
      onClick={() => onNavigate?.(item)}
      tabIndex={0}
      onKeyDown={(e) => e.key === 'Enter' && onNavigate?.(item)}
      aria-label={`热榜：${item.title}`}
      sx={{
        height: '100%',
        cursor: 'pointer',
        p: 2,
        display: 'flex',
        flexDirection: 'column',
        transition: 'box-shadow .2s, border-color .2s, transform .2s',
        '&:hover': {
          boxShadow: 3,
          borderColor: 'rgba(200,16,46,0.22)',
          transform: 'translateY(-2px)',
        },
        '&:focus-visible': {
          outline: `2px solid ${theme.palette.primary.main}`,
          outlineOffset: 2,
        },
      }}
    >
      <Box sx={{ display: 'flex', alignItems: 'flex-start', gap: 1, mb: 1.5 }}>
        <AnimatedTrendIndicator trend={item.trend || 'flat'} value={trendValue} />
        <Typography
          sx={{
            flex: 1,
            fontWeight: 600,
            fontSize: 15,
            lineHeight: 1.4,
            display: '-webkit-box',
            WebkitLineClamp: 2,
            WebkitBoxOrient: 'vertical',
            overflow: 'hidden',
          }}
        >
          {item.title || '无标题'}
        </Typography>
        {(item.ai_score ?? 0) >= 80 && <HighRelevanceIndicator score={item.ai_score} />}
        <Tooltip title={copied ? '已复制' : '复制标题与链接'}>
          <Button
            size="small"
            onClick={handleCopy}
            disabled={copying}
            aria-label={`复制第 ${index + 1} 条`}
            aria-busy={copying}
            sx={{
              minWidth: 0,
              fontFamily: "'Noto Serif SC', serif",
              fontWeight: 600,
              color: 'text.secondary',
              // 暗色下 primary.main(#E23B4E)+白字约 4.27:1 略低于 AA；改用 primary.dark 达 ≥4.5:1
              '&:hover': { bgcolor: 'primary.dark', color: '#fff' },
            }}
          >
            #{index + 1}
          </Button>
        </Tooltip>
      </Box>

      <Stack direction="row" spacing={1.5} alignItems="center" flexWrap="wrap" sx={{ mb: 1.5 }}>
        <Typography variant="caption" color="text.secondary" sx={{ whiteSpace: 'nowrap' }}>
          热度
        </Typography>
        <HeatScoreBar score={item.score ?? item.hot_score ?? 0} />
        {item.ai_score != null && (
          <AIScoreIndicator score={item.ai_score} size="small" showProgress={false} />
        )}
        {relevanceScore != null && (
          <Chip
            size="small"
            color={relevanceScore >= 0.8 ? 'success' : relevanceScore >= 0.6 ? 'warning' : 'default'}
            label={`匹配度 ${relevanceScore.toFixed(2)}`}
            sx={{ height: 22, '& .MuiChip-label': { fontSize: 12, fontWeight: 600 } }}
          />
        )}
        {aiTagLabel && (
          <Chip
            size="small"
            color="primary"
            variant="outlined"
            label={aiTagLabel}
            sx={{ height: 22, '& .MuiChip-label': { fontSize: 12, fontWeight: 600 } }}
          />
        )}
      </Stack>

      <Box sx={{ display: 'flex', flexWrap: 'wrap', gap: 0.75, mb: 1.5 }}>
        {(item.platforms || [item.platform_name || item.platform].filter(Boolean))
          .slice(0, 4)
          .map((p, i) => (
            <PlatformTag
              key={p.id || i}
              platform={typeof p === 'string' ? p : p.id}
              label={typeof p === 'object' ? p.name : undefined}
            />
          ))}
      </Box>

      {aiSummary && (
        <Typography
          variant="body2"
          color="text.secondary"
          sx={{
            mb: 1.5,
            fontSize: 13,
            lineHeight: 1.6,
            display: '-webkit-box',
            WebkitLineClamp: 3,
            WebkitBoxOrient: 'vertical',
            overflow: 'hidden',
          }}
        >
          {aiSummary}
        </Typography>
      )}

      <Stack direction="row" spacing={0.5} sx={{ mt: 'auto', opacity: 0.85, '&:hover': { opacity: 1 } }}>
        <Button
          size="small"
          startIcon={<ExternalLink size={14} />}
          onClick={(e) => {
            e.stopPropagation();
            onNavigate?.(item);
          }}
        >
          详情
        </Button>
        <Button
          size="small"
          startIcon={<Heart size={14} fill={favorited ? 'currentColor' : 'none'} />}
          color={favorited ? 'error' : 'inherit'}
          onClick={handleFavorite}
          aria-pressed={favorited}
        >
          收藏
        </Button>
        <Button
          size="small"
          startIcon={<Copy size={14} />}
          color={copied ? 'success' : 'inherit'}
          onClick={handleCopy}
          aria-busy={copying}
        >
          复制
        </Button>
      </Stack>
    </Card>
  );
}
