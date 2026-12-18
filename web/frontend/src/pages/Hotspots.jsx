import { useState, useEffect, useMemo, useCallback, useRef } from 'react';
import { useNavigate } from 'react-router-dom';
import { useOpenArticle } from '../hooks/useOpenArticle';
import { MessageSquare, Rss } from 'lucide-react';
import {
  Alert,
  Box,
  Button,
  Card,
  CardContent,
  Chip,
  Divider,
  MenuItem,
  Pagination,
  Select,
  Stack,
  Typography,
} from '@mui/material';
import { DatePicker } from '@mui/x-date-pickers/DatePicker';
import dayjs from 'dayjs';
import relativeTime from 'dayjs/plugin/relativeTime';
import 'dayjs/locale/zh-cn';
import PageHeader, { StatusBadge } from '../components/common/PageHeader';
import HotspotCard from '../components/hotspots/HotspotCard';
import HotspotToolbar from '../components/hotspots/HotspotToolbar';
import HotspotFilterBar from '../components/hotspots/HotspotFilterBar';
import TrendIndicator from '../components/common/TrendIndicator';
import HeatScoreBar from '../components/common/HeatScoreBar';
import PlatformTag from '../components/common/PlatformTag';
import { usePreferences } from '../contexts/PreferencesContext';
import { useFavorites } from '../contexts/FavoritesContext';
import { getHotspots, getHotspotDates } from '../services/hotspots';
import { batchMatchKeywords } from '../services/keywords';
import { classifyTitles, domainFilter, warmupAIFilter } from '../services/aiFilter';
import FavoriteModal from '../components/common/FavoriteModal';
import { usePageState, useScrollPosition } from '../hooks/usePageState';
import { useToast } from '../components/feedback/ToastProvider';
import LoadingState from '../components/feedback/LoadingState';
import EmptyState from '../components/feedback/EmptyState';

dayjs.extend(relativeTime);
dayjs.locale('zh-cn');

// 前端缓存：按标题文本签名去重，跨路由重挂载复用；内容未变直接秒回、不发请求。
const aiFilterResultCache = new Map();
const AI_CACHE_MAX = 12;

function aiFilterSignature(titles) {
  const key = titles.map((t) => t.title || '').join('|');
  let h = 5381;
  for (let i = 0; i < key.length; i += 1) {
    h = ((h << 5) + h + key.charCodeAt(i)) | 0;
  }
  return `${h.toString(36)}:${titles.length}`;
}

const Hotspots = () => {
  const navigate = useNavigate();
  const openArticle = useOpenArticle();
  const { viewMode, setViewMode, searchHistory, addSearchHistory, clearSearchHistory } = usePreferences();
  const { addFavorite, removeFavorite, isFavorite } = useFavorites();
  const toast = useToast();
  const [data, setData] = useState([]);
  const [meta, setMeta] = useState({});
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState(null);
  // 默认按平台分组展示，不进入关键词/AI 的"匹配/未匹配"逻辑。
  const [filterMode, setFilterMode] = useState('platform');
  const [searchQuery, setSearchQuery] = useState('');
  const [activeTab, setActiveTab] = useState('all');
  const [selectedDate, setSelectedDate] = useState(null);
  const [selectedTrends, setSelectedTrends] = useState([]);
  const [selectedPlatforms, setSelectedPlatforms] = useState([]);
  const [sortBy, setSortBy] = useState('default');
  const [favoriteModalVisible, setFavoriteModalVisible] = useState(false);
  const [currentItemToFavorite, setCurrentItemToFavorite] = useState(null);
  const [defaultDateApplied, setDefaultDateApplied] = useState(false);

  // ========== 关键词分组相关状态 ==========
  const [keywordGroups, setKeywordGroups] = useState([]);
  const [keywordMatchMap, setKeywordMatchMap] = useState({});
  const [keywordLoading, setKeywordLoading] = useState(false);

  // ========== AI 筛选相关状态 ==========
  const [aiTags, setAiTags] = useState([]);
  const [aiMatchMap, setAiMatchMap] = useState({}); // data index -> {tag_id, relevance_score}
  const [aiSummaries, setAiSummaries] = useState({}); // data index -> AI 摘要文本
  const [aiLoading, setAiLoading] = useState(false);
  const [aiError, setAiError] = useState(null);
  const [aiAvailable, setAiAvailable] = useState(false);

  // ========== 日期范围选择相关状态 ==========
  const [dateRange, setDateRange] = useState([null, null]);
  const [availableDates, setAvailableDates] = useState([]);
  const [datesLoading, setDatesLoading] = useState(false);

  // ========== 分页状态（需在 captureSnapshot 之前声明，避免 TDZ） ==========
  const [currentPage, setCurrentPage] = useState(1);
  const [pageSize, setPageSize] = useState(() => {
    try { return parseInt(localStorage.getItem('hotspots_pageSize')) || 20; }
    catch { return 20; }
  });

  // 真实滚动容器是 AppShell 的主滚动区（#main-content 的父元素），而非 window。
  const getContainer = useCallback(
    () => document.getElementById('main-content')?.parentElement ?? null,
    [],
  );
  const { captureAndSave: saveScrollPos, scrollRef } = useScrollPosition({ getContainer });

  // ========== 页面状态快照（需在 usePageState 之前声明，避免 TDZ） ==========
  const captureSnapshot = useCallback(() => {
    saveScrollPos(); // 刷新 scrollRef 为当前容器滚动位置
    return {
      filterMode,
      searchQuery,
      activeTab,
      selectedDate: selectedDate ? selectedDate.toISOString() : null,
      selectedTrends,
      selectedPlatforms,
      dateRange: [dateRange[0] ? dateRange[0].toISOString() : null, dateRange[1] ? dateRange[1].toISOString() : null],
      defaultDateApplied,
      keywordGroups,
      keywordMatchMap,
      aiTags,
      aiMatchMap,
      aiAvailable,
      currentPage,
      scrollY: scrollRef.current,
      _hasData: data.length > 0,
    };
  }, [filterMode, searchQuery, activeTab, selectedDate, selectedTrends, selectedPlatforms, dateRange, defaultDateApplied, keywordGroups, keywordMatchMap, aiTags, aiMatchMap, aiAvailable, currentPage, data.length, saveScrollPos, scrollRef]);

  // ========== 页面状态保持（返回时恢复） ==========
  const { saveState, loadState, clearState, shouldRestore } = usePageState('hotspots', { getSnapshot: captureSnapshot });
  const restoredRef = useRef(false);
  const pendingScrollYRef = useRef(0);
  const isRestoringStateRef = useRef(false);
  const isRestoringFromSnapshotRef = useRef(false);

  const applySnapshot = useCallback((snapshot) => {
    if (!snapshot) return false;
    // 不恢复 filterMode：产品默认按平台分组（不分匹配/未匹配），
    // 避免旧快照把首页强制切回 keyword/ai 模式而显示匹配类 tab。
    if (snapshot.searchQuery !== undefined) setSearchQuery(snapshot.searchQuery);
    if (snapshot.activeTab !== undefined) setActiveTab(snapshot.activeTab);
    if (snapshot.selectedDate) setSelectedDate(dayjs(snapshot.selectedDate));
    if (snapshot.selectedTrends !== undefined) setSelectedTrends(snapshot.selectedTrends);
    if (snapshot.selectedPlatforms !== undefined) setSelectedPlatforms(snapshot.selectedPlatforms);
    if (snapshot.dateRange) setDateRange([
      snapshot.dateRange[0] ? dayjs(snapshot.dateRange[0]) : null,
      snapshot.dateRange[1] ? dayjs(snapshot.dateRange[1]) : null,
    ]);
    if (snapshot.defaultDateApplied !== undefined) setDefaultDateApplied(snapshot.defaultDateApplied);
    if (snapshot.keywordGroups) setKeywordGroups(snapshot.keywordGroups);
    if (snapshot.keywordMatchMap) setKeywordMatchMap(snapshot.keywordMatchMap);
    if (snapshot.aiTags) setAiTags(snapshot.aiTags);
    if (snapshot.aiMatchMap) setAiMatchMap(snapshot.aiMatchMap);
    if (snapshot.aiAvailable !== undefined) setAiAvailable(snapshot.aiAvailable);
    if (snapshot.currentPage !== undefined) setCurrentPage(snapshot.currentPage);
    if (snapshot.scrollY > 0) {
      pendingScrollYRef.current = snapshot.scrollY;
    }
    return true;
  }, []);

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
            isRestoringFromSnapshotRef.current = false;
          });
        });
        setTimeout(() => {
          isRestoringStateRef.current = false;
          isRestoringFromSnapshotRef.current = false;
        }, 300);
        return () => cancelAnimationFrame(rafId);
      } else {
        clearState();
      }
    }
    if (!shouldRestore) {
      restoredRef.current = false;
    }
  }, [shouldRestore, loadState, clearState, applySnapshot]);

  const loadAvailableDates = useCallback(async () => {
    setDatesLoading(true);
    try {
      const res = await getHotspotDates();
      const datesArray = res?.data?.dates || (Array.isArray(res?.data) ? res.data : []);
      if (res?.success && Array.isArray(datesArray)) {
        const validDates = datesArray
          .map((d) => {
            const parsed = dayjs(d);
            return { raw: d, parsed, valid: parsed.isValid() };
          })
          .filter((item) => item.valid)
          .sort((a, b) => dayjs(b.parsed).valueOf() - dayjs(a.parsed).valueOf())
          .map((item) => item.raw);

        setAvailableDates(validDates);

        if (!defaultDateApplied && validDates.length > 0) {
          const latestDateStr = validDates[0];
          const parsed = dayjs(latestDateStr);
          if (parsed.isValid()) {
            setSelectedDate(parsed);
            setDefaultDateApplied(true);
          }
        }
      }
    } catch (err) {
      console.error('Error loading available dates:', err);
    } finally {
      setDatesLoading(false);
    }
  }, [defaultDateApplied]);

  const fetchHotspots = useCallback(async () => {
    if (isRestoringFromSnapshotRef.current) return;

    setLoading(true);
    setError(null);
    // 恢复状态时保留离开前的分页位置，避免回到第 1 页。
    if (!isRestoringStateRef.current) setCurrentPage(1);
    try {
      const params = {};
      const effectiveDate = selectedDate || dayjs();
      params.date = effectiveDate.format('YYYY-MM-DD');
      if (dateRange[0]) {
        params.date = dateRange[0].format('YYYY-MM-DD');
        if (dateRange[1]) {
          params.end_date = dateRange[1].format('YYYY-MM-DD');
        }
      }
        const response = await getHotspots(params);
      if (response?.success) {
        const items = normalizeItems(response);
        setData(items);
        // 后端在指定日期无数据时，会自动回退到最近一个有数据的日期。
        // 同步前端选中的日期，避免下次请求仍用「今天」导致反复回退。
        if (response.data?.fallback && response.data?.date) {
          const fb = dayjs(response.data.date);
          if (fb.isValid()) setSelectedDate(fb);
        }
        setMeta({
          lastFetchTime: response.data?.last_fetch_time,
          nextFetchTime: response.data?.next_fetch_time,
          total: response.data?.total || data.length,
          dateDistribution: response.data?.date_distribution || null,
        });
        // 后台预热 AI 分类结果：热榜数据就绪即触发，用户点击 AI 筛选时命中缓存秒回。
        // 后端按「兴趣描述 + 标题内容」哈希去重，相同内容不会重复消耗大模型。
        warmupAIFilter(
          items.map((it) => ({
            title: it.title || '',
            source: it.platform_name || it.platform || it.groupName || '',
          }))
        );
      }
    } catch (err) {
      setError(err.message || '获取热榜数据失败');
    } finally {
      setLoading(false);
    }
  }, [selectedDate, dateRange]);

  const performKeywordMatch = useCallback(async (items) => {
    if (!items || items.length === 0) {
      setKeywordMatchMap({});
      setKeywordGroups([]);
      return;
    }

    setKeywordLoading(true);
    try {
      const titles = items.map((item) => item.title || '');
      const res = await batchMatchKeywords(titles);

      if (res?.success && res.data) {
        const matchMap = {};
        res.data.results.forEach((r, idx) => {
          matchMap[idx] = r.matched_group_ids || [];
        });
        setKeywordMatchMap(matchMap);
        setKeywordGroups(res.data.group_definitions || []);
      }
    } catch (err) {
      console.error('关键词匹配失败:', err);
      setKeywordMatchMap({});
      setKeywordGroups([]);
    } finally {
      setKeywordLoading(false);
    }
  }, []);

  useEffect(() => {
    if (filterMode === 'keyword' && data.length > 0) {
      performKeywordMatch(data);
    }
  }, [data, filterMode, performKeywordMatch]);

  const performAIFilter = useCallback(async (items) => {
    if (!items || items.length === 0) {
      setAiMatchMap({});
      setAiTags([]);
      setAiAvailable(false);
      return;
    }

    // 仅以标题文本计算签名：分类相关性只取决于标题，跨次拉取（来源/平台字段可能
    // 略有差异）也能命中缓存，避免「返回文章后 AI 筛选又重算 / 匹配数跳动」。
    const titles = items.map((it) => ({
      title: it.title || '',
      source: it.platform_name || it.platform || it.groupName || '',
    }));
    const sig = aiFilterSignature(titles);
    // 即时筛选需要 url 才能读取预存的领域标签（Qdrant 按 url 聚合）
    const items2 = items.map((it) => ({
      title: it.title || '',
      source: it.platform_name || it.platform || it.groupName || '',
      url: it.url_norm || it.url,
    }));

    // 相同内容已算过 → 直接复用，不发请求、不重算（秒回、稳定）
    const cached = aiFilterResultCache.get(sig);
    if (cached) {
      setAiTags(cached.tags);
      setAiMatchMap(cached.map);
      setAiSummaries(cached.summaries || {});
      setAiAvailable(true);
      setAiError(null);
      setAiLoading(false);
      return;
    }

    setAiLoading(true);
    setAiError(null);
    try {
      const res = await domainFilter(items2);

      if (res?.success && res.data) {
        const map = {};
        (res.data.results || []).forEach((r) => {
          map[r.news_item_id] = { tag_id: r.tag_id, relevance_score: r.relevance_score };
        });
        setAiMatchMap(map);
        setAiTags(res.data.tags || []);
        setAiSummaries(res.data.summaries || {});
        setAiAvailable(true);
        // 写入前端结果缓存（模块级，跨路由重挂载存活）
        aiFilterResultCache.set(sig, {
          tags: res.data.tags || [],
          map,
          summaries: res.data.summaries || {},
        });
        if (aiFilterResultCache.size > AI_CACHE_MAX) {
          const oldest = aiFilterResultCache.keys().next().value;
          if (oldest !== undefined) aiFilterResultCache.delete(oldest);
        }
      } else {
        setAiError(res?.message || 'AI 筛选失败');
        setAiMatchMap({});
        setAiTags([]);
        setAiSummaries({});
        setAiAvailable(false);
        toast.error(res?.message || 'AI 筛选失败，已回退展示全部热榜');
      }
    } catch (err) {
      console.error('AI 筛选失败:', err);
      // 暴露真实错误，避免一直误导成「网络超时 / 检查 API Key」
      const status = err?.response?.status;
      const detail =
        err?.response?.data?.detail ||
        err?.response?.data?.message ||
        err?.message ||
        '';
      let msg = 'AI 筛选请求失败（可能网络超时或后端未响应）';
      if (status === 401) {
        msg = '登录状态已失效，请退出后重新登录，再使用 AI 筛选';
      } else if (status && status >= 500) {
        msg = `AI 筛选服务异常（${status}）：${detail}`;
      } else if (status) {
        msg = `AI 筛选请求被拒绝（${status}）：${detail}`;
      } else if (err?.code === 'ECONNABORTED' || /timeout/i.test(detail)) {
        msg = 'AI 筛选请求超时（大模型计算较慢），请稍后重试';
      }
      setAiError(msg);
      setAiMatchMap({});
      setAiTags([]);
      setAiSummaries({});
      setAiAvailable(false);
      toast.error(msg + '，已回退展示全部热榜');
    } finally {
      setAiLoading(false);
    }
  }, [toast]);

  useEffect(() => {
    if (filterMode === 'ai' && data.length > 0) {
      performAIFilter(data);
    }
  }, [data, filterMode, performAIFilter]);

  useEffect(() => {
    if (!isRestoringStateRef.current) {
      setActiveTab('all');
      if (filterMode === 'ai') {
        setAiError(null);
        setAiAvailable(false);
      }
    }
  }, [filterMode]);

  useEffect(() => {
    fetchHotspots();
  }, [fetchHotspots]);

  // 文章加载完成且存在恢复滚动位置时，恢复精确滚动位置。
  // 容器高度可能随异步图片/字体回流延后撑开，故在可滚动到目标位置前多次重试。
  useEffect(() => {
    if (loading || pendingScrollYRef.current <= 0 || data.length === 0) return;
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
  }, [loading, data.length, getContainer]);

  useEffect(() => {
    loadAvailableDates();
  }, [loadAvailableDates]);

  useEffect(() => {
    const onKey = (e) => {
      if (e.key === '/' && !['INPUT', 'TEXTAREA'].includes(e.target.tagName)) {
        e.preventDefault();
        document.querySelector('[aria-label="搜索热点"]')?.focus();
      }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, []);

  const groups = useMemo(() => {
    const map = new Map();
    data.forEach((item) => {
      const g = item.platform_name ?? item.groupName ?? '默认分组';
      if (!map.has(g)) map.set(g, []);
      map.get(g).push(item);
    });
    return map;
  }, [data]);

  const keywordGroupItems = useMemo(() => {
    if (keywordGroups.length === 0 || Object.keys(keywordMatchMap).length === 0) {
      return new Map();
    }
    const map = new Map();
    data.forEach((item, idx) => {
      const matchedIds = keywordMatchMap[idx] || [];
      matchedIds.forEach((groupId) => {
        const groupDef = keywordGroups.find((g) => g.id === groupId);
        if (groupDef) {
          const groupName = groupDef.name;
          if (!map.has(groupName)) map.set(groupName, []);
          map.get(groupName).push(item);
        }
      });
    });
    return map;
  }, [data, keywordGroups, keywordMatchMap]);

  // 平台块间/二级 tab 按平台名字母升序排列（默认排序下分块顺序）。
  // 块内条目顺序仍由后端返回的 data（heat_score 降序）保证。
  const sortedPlatformKeys = useMemo(() => {
    return Array.from(groups.keys()).sort((a, b) => a.localeCompare(b));
  }, [groups]);

  const availablePlatforms = sortedPlatformKeys;

  const filtered = useMemo(() => {
    let list;

    if (filterMode === 'keyword') {
      // 默认（activeTab==='all'）显示今日全部热榜，不区分匹配/未匹配；
      // 点击具体关键词组时才筛选该组匹配条目。
      if (activeTab === 'all') {
        list = data;
      } else {
        list = keywordGroupItems.get(activeTab) || [];
      }
    } else if (filterMode === 'ai') {
      if (!aiAvailable) {
        list = data;
      } else if (activeTab === 'all') {
        list = data.filter((_, idx) => aiMatchMap[idx] !== undefined);
      } else if (activeTab === 'unmatched') {
        list = data.filter((_, idx) => aiMatchMap[idx] === undefined);
      } else {
        list = data.filter((_, idx) => aiMatchMap[idx]?.tag_id === Number(activeTab));
      }
    } else {
      list = activeTab === 'all' ? data : groups.get(activeTab) || [];
    }

    if (searchQuery.trim()) {
      const q = searchQuery.toLowerCase();
      list = list.filter((item) => (item.title || '').toLowerCase().includes(q));
    }

    if (selectedTrends.length > 0) {
      list = list.filter((item) => selectedTrends.includes(item.trend));
    }

    if (selectedPlatforms && selectedPlatforms.length > 0) {
      list = list.filter((item) => {
        const platform = item.platform_name || item.platform || item.groupName;
        return selectedPlatforms.includes(platform);
      });
    }

    // 排序（默认保持原分组/匹配顺序）
    if (sortBy === 'heat') {
      list = [...list].sort((a, b) => (b.score ?? 0) - (a.score ?? 0));
    } else if (sortBy === 'heat-asc') {
      list = [...list].sort((a, b) => (a.score ?? 0) - (b.score ?? 0));
    } else if (sortBy === 'time') {
      list = [...list].sort(
        (a, b) => dayjs(b.publish_time).valueOf() - dayjs(a.publish_time).valueOf()
      );
    }

    return list;
  }, [data, groups, keywordGroupItems, keywordMatchMap, aiAvailable, aiMatchMap, aiTags, activeTab, searchQuery, selectedTrends, selectedPlatforms, filterMode, sortBy]);

  const paginatedFiltered = useMemo(() => {
    const start = (currentPage - 1) * pageSize;
    return filtered.slice(start, start + pageSize);
  }, [filtered, currentPage, pageSize]);

  const tabItems = useMemo(() => {
    if (filterMode === 'keyword') {
      // 默认仅一个"全部热榜"主 tab（显示今日全部，不区分匹配/未匹配），
      // 各关键词组作为二级 tab，点击后筛选该组匹配条目。
      const primary = [{ key: 'all', label: '全部热榜', count: data.length }];
      const secondary = Array.from(keywordGroupItems.entries())
        .sort((entryA, entryB) => entryB[1].length - entryA[1].length)
        .map(([name, itemsList]) => ({ key: name, label: name, count: itemsList.length }));
      return { primary, secondary };
    }
    if (filterMode === 'ai') {
      if (!aiAvailable) {
        return {
          primary: [{ key: 'all', label: '全部', count: data.length }],
          secondary: [],
        };
      }
      const matchedCount = data.filter((_, idx) => aiMatchMap[idx] !== undefined).length;
      const unmatchedCount = data.length - matchedCount;
      const primary = [
        { key: 'all', label: '全部匹配', count: matchedCount },
        { key: 'unmatched', label: '未匹配', count: unmatchedCount },
      ];
      const tagCount = {};
      Object.values(aiMatchMap).forEach((m) => {
        tagCount[m.tag_id] = (tagCount[m.tag_id] || 0) + 1;
      });
      const secondary = aiTags
        .map((t) => ({ key: String(t.id), label: t.tag, count: tagCount[t.id] || 0 }))
        .sort((a, b) => b.count - a.count);
      return { primary, secondary };
    }
    const primary = [{ key: 'all', label: '全部', count: data.length }];
    const secondary = sortedPlatformKeys.map((name) => ({
      key: name,
      label: name,
      count: (groups.get(name) || []).length,
    }));
    return { primary, secondary };
  }, [data.length, groups, filterMode, keywordGroupItems, keywordMatchMap, aiAvailable, aiMatchMap, aiTags, data]);

  // 分组视图（按平台分块）：基于 filtered（已含搜索/平台/排序筛选）重新聚合，
  // 块间按平台块内平均 heat_score 降序，块内沿用 filtered 的既有顺序（默认即后端热度序）。
  const groupedBlocks = useMemo(() => {
    if (viewMode !== 'grouped') return [];
    const map = new Map();
    filtered.forEach((item) => {
      const g = item.platform_name ?? item.groupName ?? '默认分组';
      if (!map.has(g)) map.set(g, []);
      map.get(g).push(item);
    });
    // 默认排序下平台块按名字母升序；块内沿用 filtered 的既有顺序（默认即后端热度序）。
    return Array.from(map.entries())
      .map(([name, items]) => ({ name, items }))
      .sort((a, b) => a.name.localeCompare(b.name));
  }, [viewMode, filtered]);

  const statistics = useMemo(() => {
    const total = data.length;
    let dateInfo = '';

    if (dateRange[0] && dateRange[1]) {
      dateInfo = `${dateRange[0].format('YYYY-MM-DD')} ~ ${dateRange[1].format('YYYY-MM-DD')}`;
    } else if (dateRange[0]) {
      dateInfo = dateRange[0].format('YYYY-MM-DD');
    } else if (selectedDate) {
      dateInfo = selectedDate.format('YYYY-MM-DD');
    } else {
      dateInfo = dayjs().format('YYYY-MM-DD');
    }

    const distribution = meta.dateDistribution;
    const dailyStats = distribution
      ? Object.entries(distribution)
          .map(([date, count]) => {
            const parsed = dayjs(date);
            return { date, count, valid: parsed.isValid(), parsed };
          })
          .filter((item) => item.valid)
          .sort((a, b) => dayjs(b.parsed).valueOf() - dayjs(a.parsed).valueOf())
          .map(({ date, count }) => ({ date, count }))
      : null;

    return { total, dateInfo, dailyStats };
  }, [data.length, dateRange, selectedDate, meta.dateDistribution]);

  const handleNavigate = (item) => {
    saveState(captureSnapshot());
    const url = item.url_norm || item.url;
    if (!url) return;
    openArticle({
      id: url,
      title: item.title,
      platform: item.platform_name || item.platform,
      sourceDate: item._source_date,
    });
  };

  const handleFavoriteClick = (item, favorited, e) => {
    e.stopPropagation();
    if (favorited) {
      const id = item.id || item.url_norm || item.url;
      removeFavorite(id);
    } else {
      setCurrentItemToFavorite(item);
      setFavoriteModalVisible(true);
    }
  };

  const handleConfirmFavorite = (tags, remark) => {
    if (currentItemToFavorite) {
      addFavorite(currentItemToFavorite, tags, remark);
    }
    setFavoriteModalVisible(false);
    setCurrentItemToFavorite(null);
  };

  const handleDateRangeChange = (dates) => {
    setDateRange(dates || [null, null]);
    if (dates && dates[0]) {
      setSelectedDate(null);
    }
  };

  const resetFilters = () => {
    setSearchQuery('');
    setSelectedDate(null);
    setSelectedTrends([]);
    setSelectedPlatforms([]);
    setActiveTab('all');
    setDateRange([null, null]);
    setDefaultDateApplied(false);
    toast.info('筛选条件已重置');
  };

  const hasActiveFilters =
    Boolean(searchQuery.trim()) ||
    !!selectedDate ||
    !!dateRange[0] ||
    selectedTrends.length > 0 ||
    selectedPlatforms.length > 0 ||
    activeTab !== 'all';

  const todayActive = !dateRange[0] && !selectedDate;
  const quickDates = availableDates
    .slice(0, 5)
    .map((d) => dayjs(d))
    .filter((d) => d.isValid());

  return (
    <div className="hotspots-page">
      <PageHeader
        title="热榜总览"
        description="实时聚合多平台热点，支持关键词与 AI 筛选"
        tags={<StatusBadge status={error ? 'warn' : 'ok'} text={error ? '数据异常' : '采集中'} />}
        extra={
          <Stack direction="row" spacing={1} flexWrap="wrap" useFlexGap>
            <Button
              variant="outlined"
              startIcon={<MessageSquare size={16} />}
              onClick={() => navigate('/wechat')}
            >
              微信公众号订阅
            </Button>
            <Button
              variant="outlined"
              startIcon={<Rss size={16} />}
              onClick={() => navigate('/rss-content')}
            >
              RSS 订阅
            </Button>
          </Stack>
        }
      />

      {error && (
        <Alert severity="warning" sx={{ mb: 2 }} variant="outlined">
          <Typography component="span" fontWeight={600}>无法加载热榜</Typography>
          <Box component="span" sx={{ display: 'block', mt: 0.5 }}>
            {error}。请确认已运行 <Box component="code" sx={{ bgcolor: 'action.hover', px: 0.5, borderRadius: 0.5 }}>uv run python scripts/start_platform.py</Box>
          </Box>
        </Alert>
      )}

      {/* ==================== 控制面板（统一外框） ==================== */}
      <Card variant="outlined" sx={{ mb: 2, overflow: 'hidden' }}>
        <CardContent>
          <Stack direction={{ xs: 'column', sm: 'row' }} spacing={3} alignItems={{ xs: 'stretch', sm: 'center' }} flexWrap="wrap" useFlexGap>
            <Box>
              <Typography variant="overline" color="text.secondary">热点总数</Typography>
              <Typography variant="h4" sx={{ fontWeight: 700, lineHeight: 1 }}>
                {statistics.total}
                <Box component="span" sx={{ fontSize: 14, fontWeight: 500, color: 'text.secondary', ml: 0.5 }}>条</Box>
              </Typography>
            </Box>
            <Box>
              <Typography variant="caption" color="text.secondary">选择日期</Typography>
              <Typography fontWeight={600} display="block">{statistics.dateInfo}</Typography>
            </Box>

            <Stack direction="row" spacing={1} alignItems="center" flexWrap="wrap" useFlexGap>
              <DatePicker
                label="开始日期"
                value={dateRange[0]}
                onChange={(d) => handleDateRangeChange([d, dateRange[1]])}
                disableFuture
                format="YYYY-MM-DD"
                slotProps={{ textField: { size: 'small' } }}
              />
              <Typography color="text.secondary">~</Typography>
              <DatePicker
                label="结束日期"
                value={dateRange[1]}
                onChange={(d) => handleDateRangeChange([dateRange[0], d])}
                disableFuture
                format="YYYY-MM-DD"
                minDate={dateRange[0] || undefined}
                slotProps={{ textField: { size: 'small' } }}
              />
            </Stack>

            <Stack direction="row" spacing={1} flexWrap="wrap" useFlexGap>
              <Chip
                label="今天"
                clickable
                color={todayActive ? 'primary' : 'default'}
                variant={todayActive ? 'filled' : 'outlined'}
                onClick={() => { setDateRange([null, null]); setSelectedDate(null); }}
                sx={{ borderRadius: '999px' }}
              />
              {quickDates.map((parsed) => {
                const dateStr = parsed.format('YYYY-MM-DD');
                const active = dateRange[0]?.format('YYYY-MM-DD') === dateStr || selectedDate?.format('YYYY-MM-DD') === dateStr;
                return (
                  <Chip
                    key={dateStr}
                    label={parsed.format('MM/DD')}
                    clickable
                    color={active ? 'primary' : 'default'}
                    variant={active ? 'filled' : 'outlined'}
                    onClick={() => { setDateRange([parsed, parsed]); setSelectedDate(null); }}
                    sx={{ borderRadius: '999px' }}
                  />
                );
              })}
            </Stack>
          </Stack>
        </CardContent>

        {statistics.dailyStats && statistics.dailyStats.length > 1 && (
          <CardContent sx={{ pt: 0 }}>
            <Box>
              <Typography variant="caption" color="text.secondary">每日分布：</Typography>
              {statistics.dailyStats.map(({ date, count }) => {
                const parsed = dayjs(date);
                const color = count >= 50 ? 'error' : count >= 20 ? 'warning' : 'primary';
                return (
                  <Chip
                    key={date}
                    label={`${parsed.isValid() ? parsed.format('MM/DD') : date} (${count})`}
                    size="small"
                    color={color}
                    variant="outlined"
                    sx={{ m: 0.5, borderRadius: '999px' }}
                  />
                );
              })}
            </Box>
          </CardContent>
        )}

        <Divider />

        <CardContent sx={{ p: 2, '&:last-child': { pb: 2.5 } }}>
          <HotspotToolbar
            viewMode={viewMode}
            onViewModeChange={setViewMode}
            filterMode={filterMode}
            onFilterModeChange={(mode) => {
              setFilterMode(mode);
              setActiveTab('all');
            }}
            onSearch={setSearchQuery}
            onSearchCommit={(q) => q.trim() && addSearchHistory(q.trim())}
            lastFetchTime={formatTime(meta.lastFetchTime)}
            nextFetchTime={formatTime(meta.nextFetchTime)}
            selectedTrends={selectedTrends}
            onTrendsChange={setSelectedTrends}
            selectedPlatforms={selectedPlatforms}
            onPlatformsChange={setSelectedPlatforms}
            availablePlatforms={availablePlatforms}
            onReset={resetFilters}
            hasActiveFilters={hasActiveFilters}
            sortBy={sortBy}
            onSortChange={setSortBy}
            searchHistory={searchHistory}
            onClearSearchHistory={clearSearchHistory}
          />
        </CardContent>

        {filterMode === 'ai' && (
          <CardContent sx={{ px: 2, pt: 0, pb: 1.5 }}>
            {aiLoading ? (
              <Alert severity="info" variant="outlined">
                <Typography component="span" fontWeight={600}>AI 筛选进行中</Typography>
                <Box component="span" sx={{ display: 'block', mt: 0.5 }}>
                  AI 正在分析 {data.length} 条热榜并分组，首次计算可能需要一点时间，请稍候…
                </Box>
              </Alert>
            ) : aiError ? (
              <Alert severity="warning" variant="outlined">
                <Typography component="span" fontWeight={600}>AI 筛选暂不可用</Typography>
                <Box component="span" sx={{ display: 'block', mt: 0.5 }}>
                  {aiError}。已回退展示全部热榜，请在「AI 智能配置」页检查 API Key 与兴趣描述。
                </Box>
              </Alert>
            ) : aiAvailable ? (
              <Alert severity="success" variant="outlined">
                <Typography component="span" fontWeight={600}>AI 筛选完成</Typography>
                <Box component="span" sx={{ display: 'block', mt: 0.5 }}>
                  已匹配 {data.filter((_, idx) => aiMatchMap[idx] !== undefined).length} 条 · {aiTags.length} 个标签
                </Box>
              </Alert>
            ) : null}
          </CardContent>
        )}

        {filterMode === 'keyword' && keywordLoading && (
          <CardContent sx={{ px: 2, pt: 0, pb: 1.5 }}>
            <Alert severity="info" variant="outlined">
              <Typography component="span" fontWeight={600}>正在匹配关键词...</Typography>
              <Box component="span" sx={{ display: 'block', mt: 0.5 }}>
                后台正在对热榜标题进行关键词分组匹配，请稍候
              </Box>
            </Alert>
          </CardContent>
        )}

        <CardContent sx={{ px: 2, pt: 0, '&:last-child': { pb: 2 } }}>
          <HotspotFilterBar
            primaryItems={tabItems.primary}
            secondaryItems={tabItems.secondary}
            activeKey={activeTab}
            onChange={setActiveTab}
          />
        </CardContent>
      </Card>

      {loading ? (
        <LoadingState rows={6} />
      ) : viewMode === 'grouped' ? (
        groupedBlocks.length > 0 ? (
          <div className="hotspot-groups" role="feed" aria-busy={loading} key="grouped-view">
            {groupedBlocks.map((block) => (
              <section key={block.name} className="hotspot-group" aria-label={`${block.name} 平台热榜`}>
                <Box
                  className="hotspot-group-header"
                  sx={{
                    display: 'flex',
                    alignItems: 'center',
                    gap: 1,
                    position: 'sticky',
                    top: 0,
                    zIndex: 1,
                    bgcolor: 'background.default',
                    py: 1,
                    mb: 1,
                  }}
                >
                  <PlatformTag platform={block.name} />
                  <Typography variant="subtitle1" fontWeight={700}>
                    {block.name}
                  </Typography>
                  <Chip size="small" variant="outlined" label={`均热度 ${Math.round(block.avg)}`} />
                  <Typography variant="body2" color="text.secondary">
                    {block.items.length} 条
                  </Typography>
                </Box>
                <div className="hotspot-grid stagger">
                  {block.items.map((item, index) => {
                    const di = data.indexOf(item);
                    const score = di >= 0 ? aiMatchMap[di]?.relevance_score : undefined;
                    const summary = di >= 0 ? aiSummaries[di] : undefined;
                    const matchedTag = di >= 0 ? aiMatchMap[di] : undefined;
                    const tagLabel = matchedTag
                      ? aiTags.find((t) => t.id === matchedTag.tag_id)?.tag
                      : undefined;
                    return (
                      <HotspotCard
                        key={item.id || index}
                        item={{ ...item, favorited: isFavorite(item.id || item.url_norm || item.url) }}
                        index={index}
                        relevanceScore={filterMode === 'ai' ? score : undefined}
                        aiSummary={filterMode === 'ai' && summary ? summary : undefined}
                        aiTagLabel={filterMode === 'ai' && tagLabel ? tagLabel : undefined}
                        onNavigate={handleNavigate}
                        onFavorite={handleFavoriteClick}
                      />
                    );
                  })}
                </div>
              </section>
            ))}
          </div>
        ) : (
          <EmptyState
            title="暂无热榜数据"
            description="尝试调整筛选条件或选择其他日期"
            actionLabel={hasActiveFilters ? '清除筛选' : undefined}
            onAction={hasActiveFilters ? resetFilters : undefined}
          />
        )
      ) : paginatedFiltered.length > 0 ? (
        viewMode === 'card' ? (
          <div className="hotspot-grid stagger" role="feed" aria-busy={loading} key={`grid-page-${currentPage}`}>
            {paginatedFiltered.map((item, index) => {
              const di = data.indexOf(item);
              const score = di >= 0 ? aiMatchMap[di]?.relevance_score : undefined;
              const summary = di >= 0 ? aiSummaries[di] : undefined;
              const matchedTag = di >= 0 ? aiMatchMap[di] : undefined;
              const tagLabel = matchedTag
                ? aiTags.find((t) => t.id === matchedTag.tag_id)?.tag
                : undefined;
              return (
                <HotspotCard
                  key={item.id || index}
                  item={{ ...item, favorited: isFavorite(item.id || item.url_norm || item.url) }}
                  index={index}
                  relevanceScore={filterMode === 'ai' ? score : undefined}
                  aiSummary={filterMode === 'ai' && summary ? summary : undefined}
                  aiTagLabel={filterMode === 'ai' && tagLabel ? tagLabel : undefined}
                  onNavigate={handleNavigate}
                  onFavorite={handleFavoriteClick}
                />
              );
            })}
          </div>
        ) : (
          <div role="feed" aria-busy={loading} key={`list-page-${currentPage}`} style={{ animation: 'fadeIn 0.25s ease-in' }}>
            {paginatedFiltered.map((item, index) => {
              const di = data.indexOf(item);
              const score = di >= 0 ? aiMatchMap[di]?.relevance_score : undefined;
              return (
                <div
                  key={item.id || index}
                  className="hotspot-list-item"
                  onClick={() => handleNavigate(item)}
                  onKeyDown={(e) => e.key === 'Enter' && handleNavigate(item)}
                  tabIndex={0}
                  role="article"
                >
                  <Typography component="span" color="text.secondary" className="list-rank">#{index + 1}</Typography>
                  <TrendIndicator trend={item.trend} />
                  <span className="list-title">{item.title}</span>
                  {filterMode === 'ai' && score != null && (
                    <Chip
                      size="small"
                      color={score >= 0.8 ? 'success' : score >= 0.6 ? 'warning' : 'default'}
                      label={`匹配度 ${score.toFixed(2)}`}
                    />
                  )}
                  {filterMode === 'ai' && (() => {
                    const di = data.indexOf(item);
                    const matchedTag = di >= 0 ? aiMatchMap[di] : undefined;
                    const label = matchedTag
                      ? aiTags.find((t) => t.id === matchedTag.tag_id)?.tag
                      : undefined;
                    return label ? (
                      <Chip size="small" color="primary" variant="outlined" label={label} />
                    ) : null;
                  })()}
                  <HeatScoreBar score={item.score} />
                  <PlatformTag platform={item.platform_name || item.platform || 'weibo'} />
                </div>
              );
            })}
          </div>
        )
      ) : (
        <EmptyState
          title="暂无热榜数据"
          description="尝试调整筛选条件或选择其他日期"
          actionLabel={hasActiveFilters ? '清除筛选' : undefined}
          onAction={hasActiveFilters ? resetFilters : undefined}
        />
      )}

      {filtered.length > 0 && viewMode !== 'grouped' && (
        <Stack direction={{ xs: 'column', sm: 'row' }} spacing={2} alignItems="center" justifyContent="center" sx={{ mt: 2 }}>
          <Typography variant="body2" color="text.secondary">
            共 {filtered.length} 条 · 第 {Math.min((currentPage - 1) * pageSize + 1, filtered.length)}-{Math.min(currentPage * pageSize, filtered.length)} 条
          </Typography>
          <Pagination
            page={currentPage}
            count={Math.ceil(filtered.length / pageSize)}
            onChange={(_, page) => { setCurrentPage(page); window.scrollTo({ top: 0, behavior: 'smooth' }); }}
            color="primary"
            shape="rounded"
          />
          <Select
            size="small"
            value={String(pageSize)}
            onChange={(e) => {
              const s = Number(e.target.value);
              setPageSize(s);
              localStorage.setItem('hotspots_pageSize', String(s));
              setCurrentPage(1);
            }}
            sx={{ minWidth: 96 }}
          >
            {['10', '20', '50', '100'].map((o) => (
              <MenuItem key={o} value={o}>{o} 条/页</MenuItem>
            ))}
          </Select>
        </Stack>
      )}

      <FavoriteModal
        visible={favoriteModalVisible}
        item={currentItemToFavorite}
        onCancel={() => {
          setFavoriteModalVisible(false);
          setCurrentItemToFavorite(null);
        }}
        onConfirm={handleConfirmFavorite}
      />
    </div>
  );
};

// 从响应数据中提取出条目，规范化
const normalizeItems = (response) => {
  const hotspotsData = response?.data;
  const items = [];
  if (hotspotsData?.groups) {
    if (Array.isArray(hotspotsData.groups)) {
      hotspotsData.groups.forEach((group) => {
        (group.hotspots || []).forEach((item) => {
          items.push({
            ...item,
            groupName: group.name,
            publish_time: item.publish_time || item.created_at || item.pub_time,
            url_norm: item.url_norm || item.url,
          });
        });
      });
    } else {
      Object.entries(hotspotsData.groups).forEach(([platform, list]) => {
        (list || []).forEach((item) => {
          items.push({
            ...item,
            platform_name: item.platform_name || platform,
            publish_time: item.publish_time || item.created_at || item.pub_time,
            url_norm: item.url_norm || item.url,
          });
        });
      });
    }
  } else if (hotspotsData?.items) {
    hotspotsData.items.forEach((item) => items.push({
      ...item,
      publish_time: item.publish_time || item.created_at || item.pub_time,
      url_norm: item.url_norm || item.url,
    }));
  }
  return items.map((item, i) => ({
    ...item,
    trend: item.trend || TRENDS[i % TRENDS.length],
    // 优先使用后端返回的综合热度分 heat_score（复用 trendRadar 公式，跨平台可比）；
    // 无该字段时回退兼容字段，最后才用列表序号兜底（旧数据/未接入时的占位）。
    score: Math.round(item.heat_score ?? item.score ?? item.hot_score ?? Math.max(50, 100 - i * 3)),
    publish_time: item.publish_time || null,
    url_norm: item.url_norm || item.url || null,
  }));
};

const TRENDS = ['up', 'down', 'flat', 'new'];

const formatTime = (time) => {
  if (!time) return null;

  let d = dayjs(time);

  if (!d.isValid()) {
    const t = String(time).trim();
    if (/^\d{2}[:\-]\d{2}(:\d{2})?$/.test(t)) {
      const cleanTime = t.replace(/-/g, ':');
      const today = dayjs().format('YYYY-MM-DD');
      d = dayjs(`${today} ${cleanTime}`);
    } else if (/^\d{4}-\d{2}-\d{2}$/.test(t)) {
      d = dayjs(t);
    }
  }

  if (!d.isValid()) {
    return { relative: String(time), absolute: String(time), raw: time };
  }

  const fromNow = d.fromNow();
  const absolute = d.format('YYYY-MM-DD HH:mm');
  return { relative: fromNow, absolute, raw: time };
};

export default Hotspots;
