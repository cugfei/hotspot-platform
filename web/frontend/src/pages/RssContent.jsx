import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useOpenArticle } from '../hooks/useOpenArticle';
import { Layout, Empty, Spin, Typography, Button, Checkbox, Input, Badge, message, ConfigProvider, theme as antdTheme } from 'antd';
import { Pagination, Box, Select, MenuItem, useTheme } from '@mui/material';
import { Search } from 'lucide-react';
import { getRssFeeds, getRssFeedArticles } from '../services/rss';
import { useFavorites } from '../contexts/FavoritesContext';
import { usePageState, useScrollPosition } from '../hooks/usePageState';
import RssFilterBar from '../components/rss/RssFilterBar';
import RssArticleCard from '../components/rss/RssArticleCard';
import ArticleGroupStack from '../components/wechat/ArticleGroupStack';
import useReadState from '../hooks/useReadState';

const { Sider, Content } = Layout;
const { Text, Title } = Typography;

const PAGE_SIZE_KEY = 'rss_pageSize';

/** 把摘要里的 HTML 标签/实体剥成纯文本，避免卡片直接渲染出 <a href>... 等源码 */
function stripHtml(input) {
  const html = String(input || '');
  return html
    .replace(/<style[\s\S]*?<\/style>/gi, '')
    .replace(/<script[\s\S]*?<\/script>/gi, '')
    .replace(/<[^>]+>/g, ' ')
    .replace(/&nbsp;/gi, ' ')
    .replace(/&amp;/gi, '&')
    .replace(/&lt;/gi, '<')
    .replace(/&gt;/gi, '>')
    .replace(/&quot;/gi, '"')
    .replace(/&#0?39;/gi, "'")
    .replace(/&#8217;/gi, "'")
    .replace(/&#8220;|&#8221;/gi, '"')
    .replace(/\s+/g, ' ')
    .trim();
}

/** 生成卡片摘要：优先 summary，否则从 content 剥离 HTML 后截取 */
function buildSummary(article, maxLen = 160) {
  const raw = article.summary || article.content || '';
  const text = stripHtml(raw);
  if (!text) return '（无摘要）';
  return text.length > maxLen ? `${text.slice(0, maxLen)}…` : text;
}

/** 相对日期标签：今天 / 昨天 / N 天前 / N 周前 / 具体日期（对齐微信公众号） */
function relativeDayLabel(tsMs) {
  if (!tsMs) return '';
  const d = new Date(tsMs);
  const startToday = new Date();
  startToday.setHours(0, 0, 0, 0);
  const startItem = new Date(tsMs);
  startItem.setHours(0, 0, 0, 0);
  const diff = Math.round((startToday - startItem) / 86400000);
  if (diff === 0) return '今天';
  if (diff === 1) return '昨天';
  if (diff < 7) return `${diff} 天前`;
  if (diff < 30) return `${Math.floor(diff / 7)} 周前`;
  const y = d.getFullYear();
  const m = String(d.getMonth() + 1).padStart(2, '0');
  const day = String(d.getDate()).padStart(2, '0');
  return `${y}-${m}-${day}`;
}

const toMs = (v) => {
  if (!v) return 0;
  const t = new Date(v).getTime();
  return Number.isNaN(t) ? 0 : t;
};


/**
 * RSS 内容浏览页（原生平台页面，非 iframe）
 * 左侧：订阅源列表；右侧：文章卡片（支持搜索 / 收藏 / 分享）。
 * 点击卡片在平台内打开正文，体验与「微信内容」一致。
 * 收藏统一走 FavoritesContext，与微信/热榜一致并同步到素材中心。
 *
 * 状态缓存：离开本页（进入详情 / 刷新 / 重开标签页）时，滚动位置、选中订阅源、
 * 搜索关键词、筛选条件、分页页码均通过 usePageState 快照持久化；返回（浏览器或
 * 详情页自定义返回 navigate(-1) 触发的 POP）后无缝恢复。
 */
export default function RssContent() {
  const openArticle = useOpenArticle();
  const { addFavorite, removeFavorite, isFavorite, favorites } = useFavorites();
  const theme = useTheme();
  const isDark = theme.palette.mode === 'dark';
  const paper = theme.palette.background.paper;
  const [feeds, setFeeds] = useState([]);
  const [selectedFeedIds, setSelectedFeedIds] = useState([]);
  const [articles, setArticles] = useState([]);
  const [loadingFeeds, setLoadingFeeds] = useState(false);
  const [loadingArticles, setLoadingArticles] = useState(false);

  // 搜索 / 收藏
  const [searchText, setSearchText] = useState('');
  const [onlyFav, setOnlyFav] = useState(false);

  // 正文状态筛选 / 时间排序 / 只看未读
  const [statusFilter, setStatusFilter] = useState(''); // '' | 'has_content' | 'no_content'
  const [sortOrder, setSortOrder] = useState('newest'); // 'newest' | 'oldest'
  const [unreadOnly, setUnreadOnly] = useState(false);
  const [feedSearch, setFeedSearch] = useState('');
  const [selectedIds, setSelectedIds] = useState(() => new Set());
  const { isRead, markRead, markReadMany } = useReadState();

  // ========== 分页状态 ==========
  const [currentPage, setCurrentPage] = useState(1);
  const [pageSize, setPageSize] = useState(() => {
    try {
      return parseInt(localStorage.getItem(PAGE_SIZE_KEY), 10) || 20;
    } catch {
      return 20;
    }
  });

  // ========== 页面状态快照与恢复（返回 / 刷新 / 重开标签页后恢复） ==========
  // 始终指向最新的 captureSnapshot，规避滚动/卸载监听中的 stale closure。
  const captureRef = useRef(() => ({}));
  // 提供 getSnapshot，使组件卸载（如点击文章进入详情的 SPA 跳转）时也能
  // 自动保存离开前的确切状态，浏览器返回与自定义返回按钮均可恢复。
  const { saveState, loadState, clearState, shouldRestore } = usePageState('rss-content', {
    getSnapshot: () => captureRef.current(),
  });
  // 真实滚动容器是 AppShell 的主滚动区（#main-content 的父元素），而非 window。
  // 首帧可能尚未就绪时返回 null，由调用处重试/兜底，避免静默错写到 window。
  const getContainer = useCallback(
    () => document.getElementById('main-content')?.parentElement ?? null,
    [],
  );
  const { captureAndSave: saveScrollPos, scrollRef, setScrollY } = useScrollPosition({ getContainer });
  const restoredRef = useRef(false);
  const pendingScrollYRef = useRef(0);
  const isRestoringStateRef = useRef(false);
  const restoredSelectedFeedIdsRef = useRef([]);

  const captureSnapshot = useCallback(() => {
    saveScrollPos(); // 刷新 scrollRef 为当前容器滚动位置
    return {
      selectedFeedIds,
      searchText,
      onlyFav,
      statusFilter,
      sortOrder,
      unreadOnly,
      currentPage,
      pageSize,
      scrollY: scrollRef.current,
      _hasData: articles.length > 0,
    };
  }, [selectedFeedIds, searchText, onlyFav, statusFilter, sortOrder, unreadOnly, currentPage, pageSize, articles.length, saveScrollPos, scrollRef]);

  const applySnapshot = useCallback((snapshot) => {
    if (!snapshot) return false;
    if (snapshot.selectedFeedIds !== undefined) {
      restoredSelectedFeedIdsRef.current = snapshot.selectedFeedIds;
      setSelectedFeedIds(snapshot.selectedFeedIds);
    }
    if (snapshot.searchText !== undefined) setSearchText(snapshot.searchText);
    if (snapshot.onlyFav !== undefined) setOnlyFav(snapshot.onlyFav);
    if (snapshot.statusFilter !== undefined) setStatusFilter(snapshot.statusFilter);
    if (snapshot.sortOrder !== undefined) setSortOrder(snapshot.sortOrder);
    if (snapshot.unreadOnly !== undefined) setUnreadOnly(snapshot.unreadOnly);
    if (snapshot.currentPage !== undefined) setCurrentPage(snapshot.currentPage);
    if (snapshot.pageSize !== undefined) setPageSize(snapshot.pageSize);
    if (snapshot.scrollY > 0) pendingScrollYRef.current = snapshot.scrollY;
    return true;
  }, []);

  useEffect(() => {
    captureRef.current = captureSnapshot;
  }, [captureSnapshot]);

  // 返回（POP）时恢复：浏览器返回、详情页自定义返回按钮均触发 POP。
  // 整页刷新 / 重开标签页时 React Router 的 navigationType 默认即为 POP，故一并覆盖。
  useEffect(() => {
    if (shouldRestore && !restoredRef.current) {
      restoredRef.current = true;
      const saved = loadState();
      if (saved && saved._hasData) {
        isRestoringStateRef.current = true;
        applySnapshot(saved);
        const rafId = requestAnimationFrame(() => {
          requestAnimationFrame(() => {
            isRestoringStateRef.current = false;
          });
        });
        setTimeout(() => {
          isRestoringStateRef.current = false;
        }, 300);
        return () => cancelAnimationFrame(rafId);
      }
      clearState();
    }
    if (!shouldRestore) {
      restoredRef.current = false;
      clearState();
    }
  }, [shouldRestore, loadState, clearState, applySnapshot]);

  const toggleFav = (a) => {
    if (isFavorite(a.id)) {
      removeFavorite(a.id);
    } else {
      const feed = feeds.find((f) => f.id === a.feed_id);
      addFavorite(
        {
          id: a.id,
          title: a.title,
          url_norm: a.url,
          url: a.url,
          platform_id: 'RSS',
          platform_name: feed?.name, // 记录具体订阅源名称，收藏列表可显示来源
          content: a.content || a.summary,
        },
        [],
        '',
      );
    }
  };

  // 订阅源加载：守卫选中的订阅源，避免覆盖从快照恢复的值。
  useEffect(() => {
    (async () => {
      setLoadingFeeds(true);
      try {
        const res = await getRssFeeds({ enabled: true });
        const list = res?.data?.feeds || res?.feeds || [];
        setFeeds(list);
        const restored = restoredSelectedFeedIdsRef.current;
        setSelectedFeedIds((prev) => {
          const valid = (arr) =>
            Array.isArray(arr) &&
            arr.length > 0 &&
            arr.every((id) => list.some((f) => f.id === id));
          if (valid(prev)) return prev;
          if (restored && valid(restored)) return restored;
          return []; // 空数组 = 全部订阅源（对齐微信「全部公众号」）
        });
      } catch (e) {
        message.error('加载 RSS 订阅源失败');
      } finally {
        setLoadingFeeds(false);
      }
    })();
  }, []);

  // 文章加载：按所选订阅源并行拉取（空数组=全部订阅源），前端去重合并
  useEffect(() => {
    const ids =
      selectedFeedIds.length > 0
        ? selectedFeedIds
        : feeds.map((f) => f.id);
    if (ids.length === 0) {
      setArticles([]);
      setLoadingArticles(false);
      return;
    }
    let cancelled = false;
    (async () => {
      setLoadingArticles(true);
      try {
        const results = await Promise.all(
          ids.map((id) =>
            getRssFeedArticles(id, { limit: 200 })
              .then((r) => r?.data?.articles || r?.articles || [])
              .catch(() => []),
          ),
        );
        if (cancelled) return;
        const seen = new Set();
        const merged = [];
        results.flat().forEach((a) => {
          if (a && !seen.has(a.id)) {
            seen.add(a.id);
            merged.push(a);
          }
        });
        setArticles(merged);
      } catch (e) {
        if (!cancelled) message.error('加载文章失败');
      } finally {
        if (!cancelled) setLoadingArticles(false);
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [selectedFeedIds, feeds]);

  const selectedFeedLabel = useMemo(() => {
    if (selectedFeedIds.length === 0) return '全部订阅源';
    if (selectedFeedIds.length === 1) {
      return feeds.find((f) => f.id === selectedFeedIds[0])?.name || '订阅源';
    }
    return `已选 ${selectedFeedIds.length} 个订阅源`;
  }, [selectedFeedIds, feeds]);

  const filteredFeeds = useMemo(() => {
    const q = feedSearch.trim().toLowerCase();
    if (!q) return feeds;
    return feeds.filter((f) => f.name.toLowerCase().includes(q));
  }, [feeds, feedSearch]);

  const feedCounts = useMemo(() => {
    const m = {};
    articles.forEach((a) => {
      if (a.feed_id) m[a.feed_id] = (m[a.feed_id] || 0) + 1;
    });
    return m;
  }, [articles]);

  // 客户端过滤：搜索（标题/摘要）+ 只看收藏 + 正文状态 + 只看未读，并按时间排序
  const visibleArticles = useMemo(() => {
    const kw = searchText.trim().toLowerCase();
    const list = articles.filter((a) => {
      if (onlyFav && !favorites.some((f) => f.id === a.id)) return false;
      if (statusFilter === 'has_content' && !a.has_content) return false;
      if (statusFilter === 'no_content' && a.has_content) return false;
      if (unreadOnly && isRead(a.id)) return false;
      if (!kw) return true;
      const hay = `${a.title || ''} ${a.summary || ''}`.toLowerCase();
      return hay.includes(kw);
    });
    return [...list].sort((x, y) => {
      const tx = new Date(x.publish_time || x.created_at || 0).getTime();
      const ty = new Date(y.publish_time || y.created_at || 0).getTime();
      return sortOrder === 'newest' ? ty - tx : tx - ty;
    });
  }, [articles, searchText, onlyFav, favorites, statusFilter, unreadOnly, isRead, sortOrder]);

  // 分页钳制：筛选后页码越界时回退到最后一页，避免空屏。
  const totalPages = Math.max(1, Math.ceil(visibleArticles.length / pageSize));
  useEffect(() => {
    if (currentPage > totalPages) setCurrentPage(totalPages);
  }, [visibleArticles.length, pageSize, currentPage, totalPages]);

  const safePage = Math.min(currentPage, totalPages);
  const pagedArticles = useMemo(
    () => visibleArticles.slice((safePage - 1) * pageSize, safePage * pageSize),
    [visibleArticles, safePage, pageSize],
  );

  // 按发布日期分组（对齐微信公众号：今天 / 昨天 / N 天前 / N 周前 / 具体日期）
  const articleGroups = useMemo(() => {
    const map = new Map();
    pagedArticles.forEach((a) => {
      const t = toMs(a.publish_time) || toMs(a.created_at) || 0;
      const d = new Date(t);
      const y = d.getFullYear();
      const m = String(d.getMonth() + 1).padStart(2, '0');
      const day = String(d.getDate()).padStart(2, '0');
      const key = t ? `${y}-${m}-${day}` : 'unknown';
      const label = t ? `${relativeDayLabel(t)} · ${m}-${day}` : '未知日期';
      if (!map.has(key)) map.set(key, { key, label, ts: t, items: [] });
      map.get(key).items.push(a);
    });
    const arr = [...map.values()];
    arr.sort((x, y) => y.ts - x.ts);
    return arr;
  }, [pagedArticles]);

  // 文章加载完成且存在恢复滚动位置时，恢复精确滚动位置。
  // 容器高度可能随异步图片/字体回流延后撑开，故在可滚动到目标位置前多次重试。
  useEffect(() => {
    if (loadingArticles || pendingScrollYRef.current <= 0 || articles.length === 0) return;
    const targetY = pendingScrollYRef.current;
    let tries = 0;
    let raf = 0;
    const trySet = () => {
      const el = getContainer();
      if (!el) {
        raf = requestAnimationFrame(trySet);
        return;
      }
      if (el.scrollHeight - el.clientHeight >= targetY || tries > 20) {
        pendingScrollYRef.current = 0;
        el.scrollTop = targetY; // eslint-disable-line no-param-reassign
        return;
      }
      tries += 1;
      raf = requestAnimationFrame(trySet);
    };
    raf = requestAnimationFrame(trySet);
    return () => cancelAnimationFrame(raf);
  }, [loadingArticles, articles.length, getContainer]);

  // 滚动节流保存：确保刷新 / 异常退出也能保留最新滚动位置。
  useEffect(() => {
    let container = null;
    let timer = null;
    let raf = 0;
    const onScroll = () => {
      if (timer) return;
      timer = setTimeout(() => {
        timer = null;
        saveState(captureRef.current());
      }, 200);
    };
    const attach = () => {
      container = getContainer();
      if (!container) {
        raf = requestAnimationFrame(attach);
        return;
      }
      container.addEventListener('scroll', onScroll, { passive: true });
    };
    attach();
    return () => {
      if (raf) cancelAnimationFrame(raf);
      if (timer) clearTimeout(timer);
      if (container) container.removeEventListener('scroll', onScroll);
    };
  }, [getContainer, saveState]);

  // 卸载 / 页面隐藏兜底保存（捕获最新状态快照）。
  useEffect(() => {
    const onHide = () => {
      saveScrollPos();
      saveState(captureRef.current());
    };
    window.addEventListener('pagehide', onHide);
    window.addEventListener('beforeunload', onHide);
    return () => {
      window.removeEventListener('pagehide', onHide);
      window.removeEventListener('beforeunload', onHide);
    };
  }, [saveState, saveScrollPos]);

  const handleFeedToggle = (id) => {
    setSelectedFeedIds((prev) =>
      prev.includes(id) ? prev.filter((x) => x !== id) : [...prev, id],
    );
    setCurrentPage(1);
  };

  const handleSearchChange = (v) => {
    setSearchText(v);
    setCurrentPage(1);
  };

  const handleOnlyFavChange = (v) => {
    setOnlyFav(v);
    setCurrentPage(1);
  };

  const handleStatusChange = (v) => {
    setStatusFilter(v);
    setCurrentPage(1);
  };

  const handleSortChange = (v) => {
    setSortOrder(v);
    setCurrentPage(1);
  };

  const handleUnreadOnlyChange = (v) => {
    setUnreadOnly(v);
    setCurrentPage(1);
  };

  const toggleSelect = (id) => {
    setSelectedIds((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  };

  const clearSelection = () => setSelectedIds(new Set());

  const batchFavorite = () => {
    let added = 0;
    let skipped = 0;
    selectedIds.forEach((id) => {
      const a = articles.find((x) => x.id === id);
      if (!a) return;
      if (isFavorite(id)) {
        skipped += 1;
        return;
      }
      const feed = feeds.find((f) => f.id === a.feed_id);
      const ok = addFavorite(
        {
          id: a.id,
          title: a.title,
          url_norm: a.url,
          url: a.url,
          platform_id: 'RSS',
          platform_name: feed?.name,
          content: a.content || a.summary,
        },
        [],
        '',
        { silent: true },
      );
      if (ok) added += 1;
      else skipped += 1;
    });
    if (added > 0) {
      message.success(`已批量收藏 ${added} 篇${skipped ? `，${skipped} 篇已收藏过` : ''}`);
    } else if (skipped > 0) {
      message.warning('所选内容均已收藏');
    }
    clearSelection();
  };

  const batchCopy = () => {
    const links = [...selectedIds]
      .map((id) => `${window.location.origin}/articles/rss-${id}`)
      .join('\n');
    navigator.clipboard?.writeText(links);
    message.success(`已复制 ${selectedIds.size} 条链接`);
    clearSelection();
  };

  const batchMarkRead = () => {
    markReadMany([...selectedIds]);
    message.success(`已将 ${selectedIds.size} 篇标记为已读`);
    clearSelection();
  };

  const handleOpenArticle = (a) => {
    markRead(a.id); // 打开即标记已读
    saveState(captureSnapshot()); // 进入详情前保存完整状态
    openArticle({ id: `rss-${a.id}`, title: a.title, platform: a.feed_name });
  };

  const handleCopyLink = (a) => {
    const link = `${window.location.origin}/articles/rss-${a.id}`;
    navigator.clipboard?.writeText(link);
    message.success('已复制平台链接');
  };

  const handlePageChange = (_, page) => {
    setCurrentPage(page);
    setScrollY(0);
  };

  const handlePageSizeChange = (e) => {
    const size = Number(e.target.value);
    setPageSize(size);
    try {
      localStorage.setItem(PAGE_SIZE_KEY, String(size));
    } catch {
      /* 忽略 localStorage 写入异常 */
    }
    setCurrentPage(1);
  };

  return (
    <ConfigProvider
      theme={{
        token: {
          colorPrimary: '#C8102E',
          borderRadius: 8,
          fontSize: 14,
        },
        algorithm: isDark ? antdTheme.darkAlgorithm : antdTheme.defaultAlgorithm,
      }}
    >
      <Layout
        style={{
          background: 'transparent',
          minHeight: 'calc(100vh - 64px - 24px - 40px)',
        }}
      >
      <Sider
        width={260}
        breakpoint="lg"
        collapsedWidth={0}
        theme={isDark ? 'dark' : 'light'}
        style={{
          borderRadius: 12,
          marginRight: 16,
          border: `1px solid ${isDark ? 'rgba(255,255,255,0.08)' : 'rgba(200,16,46,0.12)'}`,
          overflow: 'auto',
        }}
      >
        <div
          style={{
            padding: '12px 16px',
            fontWeight: 600,
            borderBottom: `1px solid ${isDark ? 'rgba(255,255,255,0.08)' : 'rgba(200,16,46,0.12)'}`,
            position: 'sticky',
            top: 0,
            background: paper,
            zIndex: 1,
          }}
        >
          RSS 订阅源
        </div>
        <div className="rss-mp-filter">
          <Input
            prefix={<Search size={14} />}
            placeholder="搜索订阅源"
            value={feedSearch}
            onChange={(e) => setFeedSearch(e.target.value)}
            allowClear
            size="small"
            style={{ marginBottom: 12 }}
          />
          <Spin spinning={loadingFeeds}>
            <div className="rss-mp-list">
              <Checkbox
                className="rss-mp-item rss-mp-all"
                checked={selectedFeedIds.length === 0}
                onChange={() => setSelectedFeedIds([])}
              >
                全部订阅源
              </Checkbox>
              {filteredFeeds.length === 0 ? (
                <Empty
                  image={Empty.PRESENTED_IMAGE_SIMPLE}
                  description="暂无订阅源"
                  style={{ marginTop: 24 }}
                />
              ) : (
                filteredFeeds.map((f) => (
                  <Checkbox
                    key={f.id}
                    className="rss-mp-item"
                    checked={selectedFeedIds.includes(f.id)}
                    onChange={() => handleFeedToggle(f.id)}
                  >
                    <span className="rss-mp-item-text">
                      <span className="rss-mp-item-name" title={f.name}>
                        {f.name}
                      </span>
                      <Badge
                        count={feedCounts[f.id] || 0}
                        overflowCount={9999}
                        showZero={false}
                        style={{ marginLeft: 6, fontWeight: 400 }}
                      />
                    </span>
                  </Checkbox>
                ))
              )}
            </div>
          </Spin>
        </div>
      </Sider>

      <Content>
        <div
          style={{
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'space-between',
            gap: 12,
            marginBottom: 16,
            flexWrap: 'wrap',
          }}
        >
          <Title level={4} style={{ margin: 0 }}>
            {selectedFeedLabel}
          </Title>
        </div>

        <RssFilterBar
          status={statusFilter}
          onStatusChange={handleStatusChange}
          sort={sortOrder}
          onSortChange={handleSortChange}
          searchText={searchText}
          onSearchChange={handleSearchChange}
          onlyFav={onlyFav}
          onOnlyFavChange={handleOnlyFavChange}
          unreadOnly={unreadOnly}
          onUnreadOnlyChange={handleUnreadOnlyChange}
          resultCount={visibleArticles.length}
        />

        {selectedIds.size > 0 && (
          <div
            style={{
              display: 'flex',
              alignItems: 'center',
              gap: 12,
              flexWrap: 'wrap',
              padding: '10px 14px',
              marginBottom: 16,
              background: paper,
              borderRadius: 12,
              border: '1px solid rgba(200,16,46,0.30)',
              boxShadow: isDark ? '0 2px 12px rgba(0,0,0,0.35)' : '0 4px 16px rgba(200,16,46,0.12)',
            }}
          >
            <Text strong>已选 {selectedIds.size} 篇</Text>
            <Button type="primary" size="small" onClick={batchFavorite}>批量收藏</Button>
            <Button size="small" onClick={batchCopy}>批量复制链接</Button>
            <Button size="small" onClick={batchMarkRead}>标记已读</Button>
            <Button size="small" type="text" onClick={clearSelection}>取消选择</Button>
          </div>
        )}

        <Spin spinning={loadingArticles}>
          {visibleArticles.length === 0 ? (
            <Empty
              image={Empty.PRESENTED_IMAGE_SIMPLE}
              description={
                articles.length === 0
                  ? '该订阅源暂无文章，稍后再来看看'
                  : '没有匹配的文章，试试调整搜索词或筛选条件'
              }
              style={{ marginTop: 80 }}
            />
          ) : (
            <div role="feed" aria-busy={loadingArticles}>
              <ArticleGroupStack
                groups={articleGroups}
                forceExpand
                renderItem={(a) => (
                  <RssArticleCard
                    key={a.id}
                    article={{
                      ...a,
                      feed_name:
                        a.feed_name ||
                        feeds.find((f) => f.id === a.feed_id)?.name ||
                        'RSS',
                    }}
                    summary={buildSummary(a)}
                    dateText={
                      a.publish_time
                        ? new Date(a.publish_time).toLocaleString()
                        : a.created_at
                        ? new Date(a.created_at).toLocaleString()
                        : ''
                    }
                    read={isRead(a.id)}
                    selected={selectedIds.has(a.id)}
                    fav={isFavorite(a.id)}
                    onOpen={handleOpenArticle}
                    onToggleSelect={toggleSelect}
                    onToggleFav={toggleFav}
                    onCopyLink={handleCopyLink}
                  />
                )}
              />
            </div>
          )}
        </Spin>

        {visibleArticles.length > pageSize && (
          <Box
            sx={{
              display: 'flex',
              justifyContent: 'center',
              alignItems: 'center',
              gap: 2,
              mt: 3,
              flexWrap: 'wrap',
            }}
          >
            <Pagination
              page={safePage}
              count={totalPages}
              onChange={handlePageChange}
              color="primary"
              shape="rounded"
            />
            <Select
              size="small"
              value={String(pageSize)}
              onChange={handlePageSizeChange}
              sx={{ minWidth: 96 }}
            >
              {[10, 20, 50, 100].map((s) => (
                <MenuItem key={s} value={String(s)}>
                  每页 {s} 条
                </MenuItem>
              ))}
            </Select>
          </Box>
        )}
      </Content>
    </Layout>
    </ConfigProvider>
  );
}
