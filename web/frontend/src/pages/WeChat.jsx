import { useState, useEffect, useCallback, useMemo, useRef } from 'react';
import { useOpenArticle } from '../hooks/useOpenArticle';
import {
  Col, Row, Button, Input, Tabs, Tag, Badge, Space,
  Spin, Alert, message, Modal, Empty, Checkbox, Select, Tooltip,
} from 'antd';
import {
  Newspaper, Search, ExternalLink, Star, Plus,
} from 'lucide-react';
import dayjs from 'dayjs';
import PageHeader from '../components/common/PageHeader';
import ArticleFilterBar from '../components/wechat/ArticleFilterBar';
import ArticleGroupStack from '../components/wechat/ArticleGroupStack';
import {
  getWechatMps,
  getWechatArticles,
  getWechatStatus,
  listWechatFeaturedArticles,
  addWechatFeaturedArticle,
  getWechatFeaturedArticleTask,
  FEATURED_MP_NAME,
} from '../services/wechat';
import { usePageState, useScrollPosition } from '../hooks/usePageState';

/**
 * 统一格式化 we-mp-rss 返回的时间。
 * 兼容：ISO 字符串 / 秒级时间戳 / 毫秒级时间戳。
 */

// 时间戳（毫秒）归一到毫秒
const toMs = (val) => {
  if (!val) return null;
  let ts = typeof val === 'number' ? val : Date.parse(val);
  if (Number.isNaN(ts)) return null;
  if (ts < 1e12) ts *= 1000;
  return ts;
};

// 相对日期标签：今天 / 昨天 / N 天前 / N 周前 / 具体日期
const relativeDayLabel = (tsMs) => {
  if (!tsMs) return '';
  const d = dayjs(tsMs);
  const diff = dayjs().startOf('day').diff(d.startOf('day'), 'day');
  if (diff === 0) return '今天';
  if (diff === 1) return '昨天';
  if (diff < 7) return `${diff} 天前`;
  if (diff < 30) return `${Math.floor(diff / 7)} 周前`;
  return d.format('YYYY-MM-DD');
};

const WeChat = () => {
  const [loading, setLoading] = useState(false);
  const [mps, setMps] = useState([]);
  const [articles, setArticles] = useState([]);
  const [serviceAvailable, setServiceAvailable] = useState(true);
  const [isMockMode, setIsMockMode] = useState(false);
  const [activeTab, setActiveTab] = useState('browse');

  // 文章浏览：左侧公众号多选过滤 + 右侧筛选/分组
  const [selectedMpIds, setSelectedMpIds] = useState([]);
  const [mpSearch, setMpSearch] = useState('');
  const [keyword, setKeyword] = useState('');
  const [statusFilter, setStatusFilter] = useState('');
  const [datePreset, setDatePreset] = useState('all');
  const [dateRange, setDateRange] = useState(null);
  const [sortBy, setSortBy] = useState('newest');
  const [groupBy, setGroupBy] = useState('date');
  const [featuredFilter, setFeaturedFilter] = useState('all');
  const [featuredSearch, setFeaturedSearch] = useState('');

  const openArticle = useOpenArticle();

  // ========== 页面状态快照与恢复（浏览器返回 / 自定义返回按钮均恢复） ==========
  // captureRef 始终指向最新 captureSnapshot，规避卸载监听中的 stale closure。
  const captureRef = useRef(() => ({}));
  const { saveState, loadState, clearState, shouldRestore } = usePageState('wechat', {
    getSnapshot: () => captureRef.current(),
  });
  const restoredRef = useRef(false);
  const pendingScrollYRef = useRef(0);
  const isRestoringStateRef = useRef(false);

  // 点击文章卡片 → 在热点平台内打开全屏阅读页（含正文），并登记为阅读标签
  const openArticleDetail = (article) => {
    openArticle({ id: `wechat-${article.id}`, title: article.title, platform: '微信公众号' });
  };

  // 真实滚动容器是 AppShell 的主滚动区（#main-content 的父元素），而非 window。
  const getContainer = useCallback(
    () => document.getElementById('main-content')?.parentElement ?? null,
    [],
  );
  const { captureAndSave: saveScrollPos, scrollRef } = useScrollPosition({ getContainer });

  // 快照：保存离开时的筛选/选中/日期/排序等确切状态（日期范围序列化为 ISO）。
  const captureSnapshot = useCallback(() => {
    saveScrollPos(); // 刷新 scrollRef 为当前容器滚动位置
    return {
      activeTab,
      selectedMpIds,
      mpSearch,
      keyword,
      statusFilter,
      datePreset,
      dateRange: dateRange
        ? [dateRange[0] ? dateRange[0].toISOString() : null, dateRange[1] ? dateRange[1].toISOString() : null]
        : null,
      sortBy,
      groupBy,
      featuredFilter,
      featuredSearch,
      scrollY: scrollRef.current,
      _hasData: true,
    };
  }, [activeTab, selectedMpIds, mpSearch, keyword, statusFilter, datePreset, dateRange, sortBy, groupBy, featuredFilter, featuredSearch, saveScrollPos, scrollRef]);

  const applySnapshot = useCallback((snapshot) => {
    if (!snapshot) return false;
    if (snapshot.activeTab !== undefined) setActiveTab(snapshot.activeTab);
    if (snapshot.selectedMpIds) setSelectedMpIds(snapshot.selectedMpIds);
    if (snapshot.mpSearch !== undefined) setMpSearch(snapshot.mpSearch);
    if (snapshot.keyword !== undefined) setKeyword(snapshot.keyword);
    if (snapshot.statusFilter !== undefined) setStatusFilter(snapshot.statusFilter);
    if (snapshot.datePreset !== undefined) setDatePreset(snapshot.datePreset);
    if (snapshot.dateRange !== undefined) {
      setDateRange(snapshot.dateRange
        ? [snapshot.dateRange[0] ? dayjs(snapshot.dateRange[0]) : null, snapshot.dateRange[1] ? dayjs(snapshot.dateRange[1]) : null]
        : null);
    }
    if (snapshot.sortBy !== undefined) setSortBy(snapshot.sortBy);
    if (snapshot.groupBy !== undefined) setGroupBy(snapshot.groupBy);
    if (snapshot.featuredFilter !== undefined) setFeaturedFilter(snapshot.featuredFilter);
    if (snapshot.featuredSearch !== undefined) setFeaturedSearch(snapshot.featuredSearch);
    if (snapshot.scrollY > 0) pendingScrollYRef.current = snapshot.scrollY;
    return true;
  }, []);

  useEffect(() => {
    captureRef.current = captureSnapshot;
  }, [captureSnapshot]);

  useEffect(() => {
    if (shouldRestore && !restoredRef.current) {
      restoredRef.current = true;
      const saved = loadState();
      if (saved) {
        isRestoringStateRef.current = true;
        applySnapshot(saved);
        const rafId = requestAnimationFrame(() => {
          requestAnimationFrame(() => { isRestoringStateRef.current = false; });
        });
        return () => cancelAnimationFrame(rafId);
      }
      clearState();
    }
    if (!shouldRestore) restoredRef.current = false;
  }, [shouldRestore, loadState, clearState, applySnapshot]);

  // 文章加载完成且存在恢复滚动位置时，恢复精确滚动位置。
  // 容器高度可能随异步图片/字体回流延后撑开，故在可滚动到目标位置前多次重试。
  useEffect(() => {
    if (loading || pendingScrollYRef.current <= 0 || articles.length === 0) return;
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
  }, [loading, articles.length, getContainer]);

  // 检查服务状态
  const checkServiceStatus = async () => {
    try {
      const response = await getWechatStatus();
      if (response?.success) {
        setServiceAvailable(response.data.available);
        setIsMockMode(response.mock === true);
        return response.data.available;
      }
    } catch {
      setServiceAvailable(false);
      setIsMockMode(true);
      return false;
    }
    return true;
  };

  // ============ 数据加载 ============
  const loadMps = useCallback(async () => {
    try {
      const res = await getWechatMps({ limit: 100 });
      setMps(res?.data || []);
    } catch {
      setMps([]);
    }
  }, []);

  // we-mp-rss 的 /wx/articles 单页 limit 上限为 100，故分页累加拉取全部文章，
  // 使热点平台可浏览 we-mp-rss 中的全部历史正文（数百篇），而非仅最近 100 篇。
  const PAGE_SIZE = 100;
  const loadArticles = useCallback(async () => {
    setLoading(true);
    try {
      const fetchAll = async (extra = {}) => {
        let list = [];
        let offset = 0;
        for (;;) {
          const res = await getWechatArticles({ limit: PAGE_SIZE, offset, ...extra });
          const page = res?.data || [];
          const total = res?.total ?? 0;
          list = list.concat(page);
          if (page.length === 0 || offset + page.length >= total || list.length >= 2000) break;
          offset += PAGE_SIZE;
        }
        return list;
      };
      let list = [];
      if (selectedMpIds.length === 0) {
        list = await fetchAll();
      } else if (selectedMpIds.length === 1) {
        list = await fetchAll({ mp_id: selectedMpIds[0] });
      } else {
        const results = await Promise.all(
          selectedMpIds.map((id) => fetchAll({ mp_id: id }))
        );
        list = results.flatMap((r) => r);
      }
      setArticles(list);
    } catch {
      message.error('加载文章失败');
      setArticles([]);
    } finally {
      setLoading(false);
    }
  }, [selectedMpIds]);

  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect
    checkServiceStatus();
    loadMps();
  }, [loadMps]);

  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect
    if (activeTab === 'browse') loadArticles();
  }, [activeTab, loadArticles]);

  // ============ 精选文章 ============
  const [featuredList, setFeaturedList] = useState([]);
  const [featuredLoading, setFeaturedLoading] = useState(false);
  const [featuredAddVisible, setFeaturedAddVisible] = useState(false);
  const [featuredAddUrl, setFeaturedAddUrl] = useState('');
  const [featuredAdding, setFeaturedAdding] = useState(false);
  const [featuredTaskStatus, setFeaturedTaskStatus] = useState(null);
  const [featuredAddError, setFeaturedAddError] = useState(null);

  const loadFeatured = useCallback(async () => {
    setFeaturedLoading(true);
    try {
      const res = await listWechatFeaturedArticles({ limit: 100 });
      setFeaturedList(res?.data || []);
    } catch {
      message.error('加载精选文章失败');
    } finally {
      setFeaturedLoading(false);
    }
  }, []);

  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect
    if (activeTab === 'featured') loadFeatured();
  }, [activeTab, loadFeatured]);

  const pollFeaturedTask = (taskId) => {
    const timer = setInterval(async () => {
      try {
        const res = await getWechatFeaturedArticleTask(taskId);
        const data = res?.data?.data || res?.data;
        const st = data?.status;
        setFeaturedTaskStatus(st);
        if (st === 'success') {
          clearInterval(timer);
          setFeaturedAdding(false);
          loadFeatured();
          message.success('精选文章添加成功');
        } else if (st === 'failed') {
          clearInterval(timer);
          setFeaturedAdding(false);
          setFeaturedAddError(data?.message || '抓取失败');
        }
      } catch {
        clearInterval(timer);
        setFeaturedAdding(false);
        setFeaturedAddError('查询任务状态失败');
      }
    }, 1500);
  };

  const handleAddFeatured = async () => {
    const url = featuredAddUrl.trim();
    if (!url) {
      setFeaturedAddError('请输入文章链接');
      return;
    }
    setFeaturedAdding(true);
    setFeaturedAddError(null);
    setFeaturedTaskStatus('pending');
    try {
      const res = await addWechatFeaturedArticle(url);
      const taskId = res?.data?.task_id;
      if (!taskId) {
        setFeaturedAddError('未返回任务 ID');
        setFeaturedAdding(false);
        return;
      }
      setFeaturedTaskStatus('running');
      pollFeaturedTask(taskId);
    } catch (e) {
      setFeaturedAddError(e?.response?.data?.message || '添加失败');
      setFeaturedAdding(false);
      setFeaturedTaskStatus('failed');
    }
  };

  // ============ 文章过滤 / 分组（客户端） ============
  const dateStartMs = useMemo(() => {
    if (datePreset === 'all') return null;
    if (datePreset === 'today') return dayjs().startOf('day').valueOf();
    if (datePreset === 'week') return dayjs().subtract(7, 'day').startOf('day').valueOf();
    if (datePreset === 'month') return dayjs().subtract(30, 'day').startOf('day').valueOf();
    if (datePreset === 'custom' && dateRange && dateRange[0]) return dateRange[0].startOf('day').valueOf();
    return null;
  }, [datePreset, dateRange]);

  const dateEndMs = useMemo(() => {
    if (datePreset === 'custom' && dateRange && dateRange[1]) return dateRange[1].endOf('day').valueOf();
    return null;
  }, [datePreset, dateRange]);

  const filteredArticles = useMemo(() => {
    const q = keyword.trim().toLowerCase();
    let list = articles.filter((a) => {
      if (selectedMpIds.length > 0 && !selectedMpIds.includes(a.mp_id)) return false;
      if (q && !(a.title || '').toLowerCase().includes(q)) return false;
      if (statusFilter === 'has_content' && !a.has_content) return false;
      if (statusFilter === 'no_content' && a.has_content) return false;
      if (statusFilter === 'favorite' && !a.is_favorite) return false;
      const t = toMs(a.published_at);
      if (dateStartMs && (!t || t < dateStartMs)) return false;
      if (dateEndMs && (!t || t > dateEndMs)) return false;
      return true;
    });
    list = [...list].sort((a, b) => {
      if (sortBy === 'oldest') return (toMs(a.published_at) || 0) - (toMs(b.published_at) || 0);
      if (sortBy === 'fetch') return (toMs(a.updated_at) || 0) - (toMs(b.updated_at) || 0);
      return (toMs(b.published_at) || 0) - (toMs(a.published_at) || 0);
    });
    return list;
  }, [articles, selectedMpIds, keyword, statusFilter, dateStartMs, dateEndMs, sortBy]);

  const articleGroups = useMemo(() => {
    if (groupBy === 'flat') return null;
    const map = new Map();
    filteredArticles.forEach((a) => {
      let key;
      let label;
      let ts;
      if (groupBy === 'mp') {
        key = a.mp_id || a.mp_name || 'unknown';
        label = a.mp_name || '未知公众号';
        ts = 0;
      } else {
        const t = toMs(a.published_at) || 0;
        const d = dayjs(t);
        key = d.format('YYYY-MM-DD');
        label = `${relativeDayLabel(t)} · ${d.format('MM-DD')}`;
        ts = t;
      }
      if (!map.has(key)) map.set(key, { key, label, ts, items: [] });
      map.get(key).items.push(a);
    });
    const arr = [...map.values()];
    arr.sort((a, b) => (groupBy === 'date' ? b.ts - a.ts : a.label.localeCompare(b.label)));
    return arr;
  }, [filteredArticles, groupBy]);

  // 精选过滤
  const filteredFeatured = useMemo(() => {
    const q = featuredSearch.trim().toLowerCase();
    return featuredList.filter((a) => {
      if (q && !(a.title || '').toLowerCase().includes(q)) return false;
      if (featuredFilter === 'has_content' && !a.has_content) return false;
      if (featuredFilter === 'no_content' && a.has_content) return false;
      if (featuredFilter === 'favorite' && !a.is_favorite) return false;
      return true;
    });
  }, [featuredList, featuredSearch, featuredFilter]);

  const filteredMps = useMemo(() => {
    const q = mpSearch.trim().toLowerCase();
    return mps.filter((m) => !q || (m.name || '').toLowerCase().includes(q));
  }, [mps, mpSearch]);

  const toggleMp = (id) => {
    setSelectedMpIds((prev) =>
      prev.includes(id) ? prev.filter((x) => x !== id) : [...prev, id]
    );
  };

  // ============ 文章卡片渲染 ============
  const renderArticleItem = (article) => {
    const cover = article.cover
      ? `/api/wechat/proxy-image?url=${encodeURIComponent(article.cover)}`
      : '';
    return (
      <div
        className="wechat-article-card"
        key={article.id}
        onClick={() => openArticleDetail(article)}
      >
        {cover && <img className="wechat-article-cover" src={cover} alt="" loading="lazy" />}
        <div className="wechat-article-body">
          <div className="wechat-article-title">{article.title}</div>
          <div className="wechat-article-meta">
            <span className="wechat-article-mp">{article.mp_name}</span>
            <span className="wechat-dot">·</span>
            <span>{relativeDayLabel(toMs(article.published_at))}</span>
            {article.has_content ? (
              <Tag color="green" className="wechat-tag">有正文</Tag>
            ) : (
              <Tag color="default" className="wechat-tag">无正文</Tag>
            )}
            {article.is_favorite && <Star size={12} className="wechat-star" />}
          </div>
          {article.summary && <div className="wechat-article-summary">{article.summary}</div>}
        </div>
        <div className="wechat-article-actions" onClick={(e) => e.stopPropagation()}>
          <Tooltip title="打开微信原文">
            <Button
              size="small"
              type="text"
              icon={<ExternalLink size={14} />}
              onClick={() => window.open(article.url, '_blank')}
            />
          </Tooltip>
        </div>
      </div>
    );
  };

  const renderFeaturedItem = (article) => {
    const cover = article.cover
      ? `/api/wechat/proxy-image?url=${encodeURIComponent(article.cover)}`
      : '';
    return (
      <div
        className="wechat-article-card"
        key={article.id}
        onClick={() => openArticleDetail(article)}
      >
        {cover && <img className="wechat-article-cover" src={cover} alt="" loading="lazy" />}
        <div className="wechat-article-body">
          <div className="wechat-article-title">{article.title}</div>
          <div className="wechat-article-meta">
            <span className="wechat-article-mp">{article.mp_name}</span>
            <span className="wechat-dot">·</span>
            <span>{relativeDayLabel(toMs(article.published_at))}</span>
            {article.has_content ? (
              <Tag color="green" className="wechat-tag">有正文</Tag>
            ) : (
              <Tag color="default" className="wechat-tag">无正文</Tag>
            )}
            {article.is_favorite && <Star size={12} className="wechat-star" />}
          </div>
          {article.summary && <div className="wechat-article-summary">{article.summary}</div>}
        </div>
        <div className="wechat-article-actions" onClick={(e) => e.stopPropagation()}>
          <Tooltip title="打开微信原文">
            <Button
              size="small"
              type="text"
              icon={<ExternalLink size={14} />}
              onClick={() => window.open(article.url, '_blank')}
            />
          </Tooltip>
        </div>
      </div>
    );
  };

  // ============ 各 Tab 内容 ============
  const renderBrowseTab = () => (
    <Row gutter={[16, 16]}>
      <Col xs={24} md={6}>
        <div className="wechat-mp-filter">
          <Input
            prefix={<Search size={14} />}
            placeholder="搜索公众号"
            value={mpSearch}
            onChange={(e) => setMpSearch(e.target.value)}
            allowClear
            style={{ marginBottom: 12 }}
          />
          <div className="wechat-mp-list">
            <Checkbox
              checked={selectedMpIds.length === 0}
              onChange={() => setSelectedMpIds([])}
            >
              全部公众号
            </Checkbox>
            {filteredMps.map((mp) => (
              <Checkbox
                key={mp.id}
                checked={selectedMpIds.includes(mp.id)}
                onChange={() => toggleMp(mp.id)}
              >
                <span className="wechat-mp-item">
                  <span className="wechat-mp-item-name">{mp.name}</span>
                  <Badge
                    count={mp.article_count || 0}
                    overflowCount={999}
                    style={{ marginLeft: 6 }}
                  />
                </span>
              </Checkbox>
            ))}
          </div>
        </div>
      </Col>
      <Col xs={24} md={18}>
        <ArticleFilterBar
          keyword={keyword}
          onKeywordChange={setKeyword}
          status={statusFilter}
          onStatusChange={setStatusFilter}
          datePreset={datePreset}
          onDatePresetChange={setDatePreset}
          dateRange={dateRange}
          onDateRangeChange={setDateRange}
          sort={sortBy}
          onSortChange={setSortBy}
          groupBy={groupBy}
          onGroupByChange={setGroupBy}
          resultCount={filteredArticles.length}
        />
        <div className="wechat-article-area">
          {loading ? (
            <div style={{ textAlign: 'center', marginTop: 56 }}>
              <Spin />
            </div>
          ) : groupBy === 'flat' ? (
            <div className="wechat-article-list">
              {filteredArticles.map((a) => renderArticleItem(a))}
            </div>
          ) : (
            <ArticleGroupStack groups={articleGroups} renderItem={renderArticleItem} />
          )}
        </div>
      </Col>
    </Row>
  );

  const renderFeaturedTab = () => (
    <div>
      <div className="wechat-featured-toolbar">
        <Space wrap>
          <Input
            prefix={<Search size={14} />}
            placeholder="搜索精选文章"
            value={featuredSearch}
            onChange={(e) => setFeaturedSearch(e.target.value)}
            allowClear
            style={{ width: 220 }}
          />
          <Select
            value={featuredFilter}
            onChange={setFeaturedFilter}
            style={{ width: 120 }}
            options={[
              { value: 'all', label: '全部' },
              { value: 'has_content', label: '有正文' },
              { value: 'no_content', label: '无正文' },
              { value: 'favorite', label: '已收藏' },
            ]}
          />
          <Button type="primary" icon={<Plus size={14} />} onClick={() => setFeaturedAddVisible(true)}>
            添加精选文章
          </Button>
        </Space>
      </div>
      <div className="wechat-article-area">
        {featuredLoading ? (
          <div style={{ textAlign: 'center', marginTop: 56 }}>
            <Spin />
          </div>
        ) : filteredFeatured.length === 0 ? (
          <Empty description="暂无精选文章，点击「添加精选文章」导入" style={{ marginTop: 56 }} />
        ) : (
          <div className="wechat-article-list">
            {filteredFeatured.map((a) => renderFeaturedItem(a))}
          </div>
        )}
      </div>
    </div>
  );

  return (
    <div className="wechat-page">
      <PageHeader
        title="微信公众号"
        subtitle="公众号文章浏览与精选管理"
        icon={Newspaper}
      />

      {!serviceAvailable && (
        <Alert
          type="warning"
          showIcon
          style={{ marginBottom: 16 }}
          message={isMockMode ? '当前为演示数据（Mock 模式）' : 'we-mp-rss 服务不可用'}
          description="请确认 we-mp-rss 已启动。文章与公众号数据可能为空。"
        />
      )}

      <Tabs activeKey={activeTab} onChange={setActiveTab} items={[
        { key: 'browse', label: '文章浏览', children: renderBrowseTab() },
        { key: 'featured', label: `★ ${FEATURED_MP_NAME}`, children: renderFeaturedTab() },
      ]} />

      {/* 添加精选文章：小弹窗仅作反馈，不展示正文 */}
      <Modal
        title="添加精选文章"
        open={featuredAddVisible}
        onCancel={() => !featuredAdding && setFeaturedAddVisible(false)}
        footer={featuredAdding ? null : [
          <Button key="cancel" onClick={() => setFeaturedAddVisible(false)}>取消</Button>,
          <Button key="ok" type="primary" onClick={handleAddFeatured} disabled={!featuredAddUrl.trim()}>
            添加
          </Button>,
        ]}
        closable={!featuredAdding}
        maskClosable={!featuredAdding}
      >
        <Input
          placeholder="粘贴文章链接，例如 https://mp.weixin.qq.com/s/xxxx"
          value={featuredAddUrl}
          onChange={(e) => setFeaturedAddUrl(e.target.value)}
          onPressEnter={handleAddFeatured}
          status={featuredAddError ? 'error' : undefined}
          disabled={featuredAdding}
        />
        {featuredAddError && (
          <div className="wechat-modal-error">{featuredAddError}</div>
        )}
        {featuredAdding && (
          <div className="wechat-modal-progress">
            <Spin size="small" />{' '}
            {featuredTaskStatus === 'running' ? '正在抓取文章，请稍候…' : '正在提交任务…'}
          </div>
        )}
      </Modal>

      <style>{`
        .wechat-page { padding: 0 4px; }
        .wechat-filter-bar { margin-bottom: 16px; }
        .wechat-result-count { color: var(--color-text-muted); font-size: 13px; }
        .wechat-mp-filter {
          background: var(--color-surface);
          border: 1px solid var(--color-border);
          border-radius: 12px;
          padding: 12px;
          max-height: 70vh;
          overflow: auto;
        }
        .wechat-mp-list { display: flex; flex-direction: column; gap: 8px; margin-top: 4px; }
        .wechat-mp-item { display: inline-flex; align-items: center; }
        .wechat-mp-item-name { max-width: 120px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; display: inline-block; }
        .wechat-article-area { margin-top: 4px; }
        .wechat-article-list { display: flex; flex-direction: column; gap: 10px; }
        .wechat-group-items { display: flex; flex-direction: column; gap: 10px; }
        .wechat-group-label { font-weight: 600; color: var(--color-text); }
        .wechat-article-card {
          display: flex; gap: 14px; align-items: flex-start;
          padding: 14px; border-radius: 12px; cursor: pointer;
          background: var(--color-surface);
          border: 1px solid var(--color-border);
          transition: border-color .15s, box-shadow .15s, transform .15s;
        }
        .wechat-article-card:hover {
          border-color: var(--color-primary);
          box-shadow: var(--shadow-card);
          transform: translateY(-1px);
        }
        .wechat-article-cover {
          width: 96px; height: 72px; object-fit: cover; border-radius: 8px; flex: 0 0 auto;
          background: var(--color-bg-subtle);
        }
        .wechat-article-body { flex: 1 1 auto; min-width: 0; }
        .wechat-article-title {
          font-size: 15px; font-weight: 600; line-height: 1.4; margin-bottom: 6px;
          color: var(--color-text);
          display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical; overflow: hidden;
        }
        .wechat-article-meta {
          display: flex; align-items: center; gap: 8px; flex-wrap: wrap;
          font-size: 12px; color: var(--color-text-muted); margin-bottom: 4px;
        }
        .wechat-article-mp { color: var(--color-primary); font-weight: 500; }
        .wechat-dot { color: var(--color-text-muted); }
        .wechat-tag { margin-inline-start: 0; }
        .wechat-star { color: var(--color-warning); }
        .wechat-article-summary {
          font-size: 13px; color: var(--color-text-secondary); line-height: 1.5;
          display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical; overflow: hidden;
        }
        .wechat-article-actions { flex: 0 0 auto; align-self: center; }
        .wechat-featured-toolbar { margin-bottom: 16px; }
        .wechat-modal-error { color: var(--color-error); font-size: 12px; margin-top: 6px; }
        .wechat-modal-progress { margin-top: 10px; color: var(--color-text-secondary); font-size: 13px; }
        /* 暗色模式：mp 列表 checkbox 文字与 radio 在 #241414 上的对比度提升（继承自 antd ConfigProvider，少数状态再加固） */
        [data-theme='dark'] .wechat-mp-list .ant-checkbox-wrapper,
        [data-theme='dark'] .wechat-mp-list .ant-checkbox-wrapper span { color: var(--color-text); }
      `}</style>
    </div>
  );
};

export default WeChat;
