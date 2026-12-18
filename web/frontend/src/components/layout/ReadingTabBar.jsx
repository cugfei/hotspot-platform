import { useCallback, useEffect, useRef } from 'react';
import { useLocation, useNavigate } from 'react-router-dom';
import { Box, IconButton, Tooltip, Typography, useTheme } from '@mui/material';
import { Layers, X as Close } from 'lucide-react';
import { useReadingTabs } from '../../contexts/ReadingTabsContext';

// 从路由 pathname 反推当前激活的文章 id（与标签存储的 raw id 一致）
function getActiveIdFromLocation(pathname) {
  if (!pathname.startsWith('/articles/')) return null;
  const seg = pathname.slice('/articles/'.length);
  if (!seg) return null;
  try {
    return decodeURIComponent(seg);
  } catch {
    return seg;
  }
}

/**
 * 全局阅读标签栏：内容区顶部常驻的横向可滚动标签条。
 * 仅在存在已打开标签时显示。支持点击切换、单个关闭、关闭其他、全部关闭，
 * 以及方向键 ←/→ 在标签间移动焦点并激活（role=tablist / aria-selected）。
 */
export default function ReadingTabBar() {
  const theme = useTheme();
  const navigate = useNavigate();
  const location = useLocation();
  const { tabs, removeTab, removeOthers, removeAll } = useReadingTabs();

  const activeId = getActiveIdFromLocation(location.pathname);

  // 鼠标滚轮横向滑动：仅在标签条存在横向溢出时接管，避免影响页面纵向滚动。
  const scrollRef = useRef(null);
  useEffect(() => {
    const el = scrollRef.current;
    if (!el) return undefined;
    const onWheel = (e) => {
      if (el.scrollWidth <= el.clientWidth) return; // 无横向溢出则放行
      // 优先用横向意图(deltaX)，否则用纵向滚轮(deltaY)映射到水平滚动
      const delta = Math.abs(e.deltaX) > Math.abs(e.deltaY) ? e.deltaX : e.deltaY;
      if (delta === 0) return;
      const maxScroll = el.scrollWidth - el.clientWidth;
      const atStart = el.scrollLeft <= 0;
      const atEnd = el.scrollLeft >= maxScroll;
      // 已到边界且继续向外滚时，交还给页面纵向滚动
      if ((delta < 0 && atStart) || (delta > 0 && atEnd)) return;
      e.preventDefault();
      el.scrollLeft += delta;
    };
    el.addEventListener('wheel', onWheel, { passive: false });
    return () => el.removeEventListener('wheel', onWheel);
  }, [tabs.length]);

  const goTo = useCallback(
    (tab) => {
      const seg = encodeURIComponent(tab.id);
      const qs = tab.sourceDate ? `?date=${encodeURIComponent(tab.sourceDate)}` : '';
      navigate(`/articles/${seg}${qs}`);
    },
    [navigate]
  );

  const handleClose = useCallback(
    (tab) => {
      const isActive = tab.id === activeId;
      removeTab(tab.id);
      if (isActive) {
        const remaining = tabs.filter((t) => t.id !== tab.id);
        if (remaining.length === 0) {
          navigate('/');
        } else {
          const idx = tabs.findIndex((t) => t.id === tab.id);
          const neighbor = remaining[Math.min(idx, remaining.length - 1)];
          goTo(neighbor);
        }
      }
    },
    [tabs, activeId, removeTab, navigate, goTo]
  );

  const handleCloseOthers = useCallback(
    (tab) => {
      const isActive = tab.id === activeId;
      removeOthers(tab.id);
      if (!isActive) goTo(tab);
    },
    [activeId, removeOthers, goTo]
  );

  const handleCloseAll = useCallback(() => {
    removeAll();
    if (activeId) navigate('/');
  }, [removeAll, activeId, navigate]);

  const handleKeyDown = useCallback(
    (e) => {
      if (e.key !== 'ArrowLeft' && e.key !== 'ArrowRight') return;
      const ids = tabs.map((t) => t.id);
      const cur = ids.indexOf(activeId);
      if (cur < 0) return;
      e.preventDefault();
      const next = e.key === 'ArrowRight'
        ? ids[Math.min(cur + 1, ids.length - 1)]
        : ids[Math.max(cur - 1, 0)];
      const tab = tabs.find((t) => t.id === next);
      if (tab) goTo(tab);
    },
    [tabs, activeId, goTo]
  );

  if (tabs.length === 0) return null;

  const activeTab = tabs.find((t) => t.id === activeId);

  return (
    <Box
      sx={{
        display: 'flex',
        alignItems: 'stretch',
        height: 40,
        flexShrink: 0,
        bgcolor: 'background.paper',
        borderBottom: '1px solid',
        borderColor: 'divider',
      }}
    >
      <Box sx={{ display: 'flex', alignItems: 'center', color: 'text.secondary', px: 1.5, flexShrink: 0 }}>
        <Layers size={15} aria-hidden />
      </Box>

      {/* 可横向滚动的标签条 */}
      <Box
        ref={scrollRef}
        role="tablist"
        aria-label="已打开的文章标签"
        onKeyDown={handleKeyDown}
        sx={{
          display: 'flex',
          alignItems: 'stretch',
          gap: 0.5,
          flexGrow: 1,
          overflowX: 'auto',
          overflowY: 'hidden',
          '&::-webkit-scrollbar': { height: 4 },
          '&::-webkit-scrollbar-thumb': { bgcolor: 'divider', borderRadius: 2 },
        }}
      >
        {tabs.map((tab) => {
          const selected = tab.id === activeId;
          return (
            <Box
              key={tab.id}
              role="tab"
              aria-selected={selected}
              tabIndex={selected ? 0 : -1}
              title={tab.title}
              onClick={() => goTo(tab)}
              onKeyDown={(e) => {
                if (e.key === 'Enter' || e.key === ' ') {
                  e.preventDefault();
                  goTo(tab);
                }
              }}
              sx={{
                display: 'flex',
                alignItems: 'center',
                gap: 0.75,
                flexShrink: 0,
                maxWidth: 220,
                px: 1.25,
                cursor: 'pointer',
                borderBottom: selected ? `2px solid ${theme.palette.primary.main}` : '2px solid transparent',
                bgcolor: selected ? 'rgba(200,16,46,0.06)' : 'transparent',
                color: selected ? 'primary.main' : 'text.primary',
                fontWeight: selected ? 600 : 400,
                fontSize: 13,
                '&:hover': { bgcolor: selected ? 'rgba(200,16,46,0.10)' : 'action.hover' },
                '&:focus-visible': { outline: `2px solid ${theme.palette.primary.light}`, outlineOffset: -2 },
                transition: 'background-color .15s, color .15s',
              }}
            >
              {tab.platform && (
                <Typography
                  component="span"
                  sx={{
                    flexShrink: 0,
                    fontSize: 11,
                    px: 0.5,
                    borderRadius: '999px',
                    bgcolor: selected ? 'rgba(200,16,46,0.12)' : 'action.hover',
                    color: selected ? 'primary.main' : 'text.secondary',
                    whiteSpace: 'nowrap',
                  }}
                >
                  {tab.platform}
                </Typography>
              )}
              <Typography
                component="span"
                sx={{
                  flex: 1,
                  overflow: 'hidden',
                  textOverflow: 'ellipsis',
                  whiteSpace: 'nowrap',
                }}
              >
                {tab.title || '加载中…'}
              </Typography>
              <IconButton
                aria-label={`关闭标签 ${tab.title || ''}`}
                size="small"
                onClick={(e) => {
                  e.stopPropagation();
                  handleClose(tab);
                }}
                sx={{
                  p: 0.25,
                  flexShrink: 0,
                  '&:hover': { color: 'error.main', bgcolor: 'rgba(200,16,46,0.10)' },
                }}
              >
                <Close size={13} />
              </IconButton>
            </Box>
          );
        })}
      </Box>

      {/* 右侧常驻操作（不随标签滚动） */}
      <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.5, flexShrink: 0, px: 1.5 }}>
        {tabs.length > 1 && (
          <Tooltip title="关闭其他标签">
            <button
              type="button"
              onClick={() => activeTab && handleCloseOthers(activeTab)}
              style={{
                border: 'none',
                background: 'transparent',
                color: theme.palette.text.secondary,
                cursor: 'pointer',
                fontSize: 12,
                padding: '4px 8px',
                borderRadius: 6,
              }}
            >
              关闭其他
            </button>
          </Tooltip>
        )}
        <Tooltip title="全部关闭">
          <button
            type="button"
            onClick={handleCloseAll}
            style={{
              border: 'none',
              background: 'transparent',
              color: theme.palette.text.secondary,
              cursor: 'pointer',
              fontSize: 12,
              padding: '4px 8px',
              borderRadius: 6,
            }}
          >
            全部关闭
          </button>
        </Tooltip>
      </Box>
    </Box>
  );
}
