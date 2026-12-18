import { useState, useMemo, useRef, useEffect, useCallback } from 'react';
import { useNavigate } from 'react-router-dom';
import {
  Card,
  Tabs,
  Tag,
  Button,
  Input,
  Select,
  DatePicker,
  Space,
  Typography,
  Empty,
  Modal,
  Form,
  Drawer,
  Popconfirm,
} from 'antd';
import {
  BookMarked,
  Search,
  Filter,
  Plus,
  Trash2,
  Edit2,
  ExternalLink,
  Calendar,
  Star,
  FileText,
} from 'lucide-react';
import dayjs from 'dayjs';
import PageHeader from '../components/common/PageHeader';
import { useFavorites } from '../contexts/FavoritesContext';
import { usePageState } from '../hooks/usePageState';
import './Materials.css';

const { Text, Paragraph } = Typography;
const { RangePicker } = DatePicker;
const { Option } = Select;
const { TextArea } = Input;

const Materials = () => {
  const navigate = useNavigate();

  // ========== 页面状态快照与恢复（浏览器返回 / 自定义返回按钮均恢复） ==========
  const captureRef = useRef(() => ({}));
  const { saveState, loadState, clearState, shouldRestore } = usePageState('materials', {
    getSnapshot: () => captureRef.current(),
  });
  const restoredRef = useRef(false);
  const pendingScrollYRef = useRef(0);
  const isRestoringStateRef = useRef(false);

  const [activeTab, setActiveTab] = useState('all');
  const [searchQuery, setSearchQuery] = useState('');
  const [selectedType, setSelectedType] = useState(null);
  const [dateRange, setDateRange] = useState(null);
  const [showAdvanced, setShowAdvanced] = useState(false);
  const [sortOrder, setSortOrder] = useState('desc');
  const [editingItem, setEditingItem] = useState(null);
  const [drawerOpen, setDrawerOpen] = useState(false);
  const { favorites, removeFavorite, updateRemark, updateTags } = useFavorites();
  const [form] = Form.useForm();

  // 过滤数据
  const filtered = useMemo(() => {
    let list = favorites;

    if (activeTab !== 'all') {
      list = list.filter((item) => item.type === activeTab);
    }

    if (searchQuery.trim()) {
      const q = searchQuery.toLowerCase();
      list = list.filter(
        (item) =>
          (item.title || '').toLowerCase().includes(q) ||
          (item.remark || '').toLowerCase().includes(q) ||
          (item.tags || []).some((tag) => tag.toLowerCase().includes(q))
      );
    }

    if (selectedType) {
      list = list.filter((item) => item.type === selectedType);
    }

    if (dateRange && dateRange[0] && dateRange[1]) {
      const start = dateRange[0].startOf('day');
      const end = dateRange[1].endOf('day');
      list = list.filter((item) => {
        const addedAt = dayjs(item.addedAt);
        return addedAt.isAfter(start) && addedAt.isBefore(end);
      });
    }

    // 排序
    list = [...list].sort((a, b) => {
      if (sortOrder === 'title') {
        return (a.title || '').localeCompare(b.title || '', 'zh');
      }
      const diff = dayjs(a.addedAt).valueOf() - dayjs(b.addedAt).valueOf();
      return sortOrder === 'desc' ? -diff : diff;
    });

    return list;
  }, [favorites, activeTab, searchQuery, selectedType, dateRange, sortOrder]);

  // 获取类型标签
  const getTypeTag = (type) => {
    const types = {
      hotspot: { color: 'blue', label: '热榜' },
      article: { color: 'green', label: '网站文章' },
      wechat: { color: 'purple', label: '公众号文章' },
      rss: { color: 'cyan', label: 'RSS' },
      clip: { color: 'geekblue', label: '素材片段' },
    };
    return types[type] || { color: 'gray', label: type };
  };

  /**
   * 构造「文章详情页」路由（站内阅读页，而非原文）。
   * - 公众号文章 → /articles/wechat-<id>（ArticleDetail 走 getWechatArticleDetail）
   * - RSS 文章   → /articles/rss-<id>（ArticleDetail 走 getRssArticleDetail）
   * - 热榜/网站  → /articles/<url_norm>（ArticleDetail 走 getArticleById）
   * - 素材片段   → 跳转到其来源文章详情页
   */
  const buildDetailPath = (item) => {
    if (item.type === 'wechat') {
      const raw = (item.id || '').toString();
      const realId = raw.startsWith('wechat-') ? raw.slice('wechat-'.length) : raw;
      if (realId) return `/articles/wechat-${realId}`;
    }
    if (item.type === 'rss') {
      const raw = (item.id || '').toString();
      const realId = raw.startsWith('rss-') ? raw.slice('rss-'.length) : raw;
      if (realId) return `/articles/rss-${realId}`;
    }
    const target = item.url_norm || item.url;
    if (target) return `/articles/${encodeURIComponent(target)}`;
    return null;
  };

  // 处理点击查看详情：默认跳转到对应文章详情页
  const handleViewDetail = (item, e) => {
    if (e) e.stopPropagation();
    const path = buildDetailPath(item);
    if (path) {
      navigate(path);
    } else if (item.url) {
      // 极端情况：无可用详情页时，退化为打开原文
      window.open(item.url, '_blank', 'noopener,noreferrer');
    }
  };

  // 打开原链接（新标签）
  const openOriginal = (item) => {
    const url = item.url || item.url_norm;
    if (url) window.open(url, '_blank', 'noopener,noreferrer');
  };

  // 打开编辑
  const openEdit = (item, e) => {
    e.stopPropagation();
    setEditingItem(item);
    form.setFieldsValue({
      tags: item.tags || [],
      remark: item.remark || '',
    });
    setDrawerOpen(true);
  };

  // 保存编辑
  const handleSaveEdit = () => {
    const values = form.getFieldsValue();
    updateTags(editingItem.id, values.tags || []);
    updateRemark(editingItem.id, values.remark || '');
    setDrawerOpen(false);
    setEditingItem(null);
  };

  const tabCount = (type) => favorites.filter((f) => f.type === type).length;

  // 快照：保存离开时的筛选/搜索/日期/排序等确切状态（日期范围序列化为 ISO）。
  const captureSnapshot = useCallback(() => ({
    activeTab,
    searchQuery,
    selectedType,
    dateRange: dateRange
      ? [dateRange[0] ? dateRange[0].toISOString() : null, dateRange[1] ? dateRange[1].toISOString() : null]
      : null,
    sortOrder,
    showAdvanced,
    scrollY: window.scrollY,
    _hasData: true,
  }), [activeTab, searchQuery, selectedType, dateRange, sortOrder, showAdvanced]);

  const applySnapshot = useCallback((snapshot) => {
    if (!snapshot) return false;
    if (snapshot.activeTab !== undefined) setActiveTab(snapshot.activeTab);
    if (snapshot.searchQuery !== undefined) setSearchQuery(snapshot.searchQuery);
    if (snapshot.selectedType !== undefined) setSelectedType(snapshot.selectedType);
    if (snapshot.dateRange !== undefined) {
      setDateRange(snapshot.dateRange
        ? [snapshot.dateRange[0] ? dayjs(snapshot.dateRange[0]) : null, snapshot.dateRange[1] ? dayjs(snapshot.dateRange[1]) : null]
        : null);
    }
    if (snapshot.sortOrder !== undefined) setSortOrder(snapshot.sortOrder);
    if (snapshot.showAdvanced !== undefined) setShowAdvanced(snapshot.showAdvanced);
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

  // 收藏数据来自全局 Context，列表立即渲染，加载后恢复滚动位置
  useEffect(() => {
    if (pendingScrollYRef.current > 0) {
      const y = pendingScrollYRef.current;
      pendingScrollYRef.current = 0;
      requestAnimationFrame(() => { window.scrollTo({ top: y, behavior: 'instant' }); });
    }
  }, [filtered.length]);

  return (
    <div className="materials-page">
      <PageHeader
        title="素材中心"
        description="管理收藏的内容，点击卡片可查看文章详情"
        extra={
          <Space>
            <Button
              icon={<Filter size={16} />}
              onClick={() => setShowAdvanced((v) => !v)}
              type={showAdvanced ? 'primary' : 'default'}
            >
              高级筛选
            </Button>
            <Button
              type="primary"
              icon={<Plus size={16} />}
              onClick={() => {
                Modal.info({
                  title: '提示',
                  content: '请在热榜总览或内容详情页点击收藏按钮添加内容',
                });
              }}
            >
              添加收藏
            </Button>
          </Space>
        }
      />

      <Card style={{ marginBottom: 16 }}>
        <Space wrap size="middle" direction="vertical" style={{ width: '100%' }}>
          <Input.Search
            placeholder="搜索标题、备注或标签"
            prefix={<Search size={16} />}
            allowClear
            value={searchQuery}
            onChange={(e) => setSearchQuery(e.target.value)}
            style={{ width: 400, maxWidth: '100%' }}
          />

          {showAdvanced && (
            <Space wrap size="middle" style={{ width: '100%' }}>
              <Select
                placeholder="选择类型"
                allowClear
                value={selectedType}
                onChange={setSelectedType}
                style={{ width: 150 }}
              >
                <Option value="hotspot">热榜</Option>
                <Option value="article">网站文章</Option>
                <Option value="wechat">公众号文章</Option>
                <Option value="rss">RSS</Option>
                <Option value="clip">素材片段</Option>
              </Select>

              <RangePicker
                placeholder={['开始日期', '结束日期']}
                value={dateRange}
                onChange={setDateRange}
                allowClear
              />

              <Button
                type="text"
                onClick={() => {
                  setSelectedType(null);
                  setDateRange(null);
                  setSearchQuery('');
                  setActiveTab('all');
                }}
              >
                重置所有
              </Button>
            </Space>
          )}
        </Space>
      </Card>

      <Tabs
        activeKey={activeTab}
        onChange={setActiveTab}
        type="card"
        items={[
          { key: 'all', label: `全部 (${favorites.length})` },
          { key: 'hotspot', label: `热榜 (${tabCount('hotspot')})` },
          { key: 'article', label: `网站文章 (${tabCount('article')})` },
          { key: 'wechat', label: `公众号文章 (${tabCount('wechat')})` },
          { key: 'rss', label: `RSS (${tabCount('rss')})` },
          { key: 'clip', label: `素材片段 (${tabCount('clip')})` },
        ]}
        style={{ marginBottom: 8 }}
      />

      <div className="materials-toolbar">
        <span className="materials-toolbar__count">
          共 <strong>{filtered.length}</strong> 条素材
        </span>
        <Select
          value={sortOrder}
          onChange={setSortOrder}
          style={{ width: 140 }}
          size="small"
        >
          <Option value="desc">最近收藏</Option>
          <Option value="asc">最早收藏</Option>
          <Option value="title">按标题</Option>
        </Select>
      </div>

      {filtered.length > 0 ? (
        <div className="materials-grid">
          {filtered.map((item) => {
            const typeInfo = getTypeTag(item.type);
            const hasOriginal = !!(item.url || item.url_norm);
            return (
              <article
                key={item.id}
                className="material-card"
                role="button"
                tabIndex={0}
                aria-label={`查看素材详情：${item.title}`}
                onClick={() => handleViewDetail(item)}
                onKeyDown={(e) => {
                  if (e.key === 'Enter' || e.key === ' ') {
                    e.preventDefault();
                    handleViewDetail(item);
                  }
                }}
              >
                <div className="material-card__top">
                  <div className="material-card__tags">
                    <Tag color={typeInfo.color}>{typeInfo.label}</Tag>
                    {item.platform && <Tag>{item.platform}</Tag>}
                    {(item.tags || []).map((tag) => (
                      <Tag key={tag} color="cyan">
                        {tag}
                      </Tag>
                    ))}
                  </div>
                  <span className="material-card__goto" aria-hidden="true">
                    <FileText size={15} />
                    查看详情
                  </span>
                </div>

                <h3 className="material-card__title">{item.title}</h3>

                {item.remark && (
                  <div className="material-card__remark">
                    <Star size={13} />
                    <span>{item.remark}</span>
                  </div>
                )}

                <div className="material-card__meta">
                  <Calendar size={13} />
                  <span>{dayjs(item.addedAt).format('YYYY-MM-DD HH:mm')}</span>
                </div>

                <div
                  className="material-card__actions"
                  onClick={(e) => e.stopPropagation()}
                >
                  {hasOriginal && (
                    <a
                      className="material-card__link"
                      href={item.url || item.url_norm}
                      target="_blank"
                      rel="noopener noreferrer"
                      onClick={(e) => e.stopPropagation()}
                    >
                      <ExternalLink size={14} />
                      查看原文
                    </a>
                  )}
                  <Button
                    type="text"
                    size="small"
                    icon={<Edit2 size={14} />}
                    onClick={(e) => openEdit(item, e)}
                  >
                    编辑
                  </Button>
                  <Popconfirm
                    title="确认删除该素材？"
                    description="删除后可在收藏来源重新添加"
                    okText="删除"
                    cancelText="取消"
                    okButtonProps={{ danger: true }}
                    onConfirm={() => removeFavorite(item.id)}
                  >
                    <Button type="text" size="small" danger icon={<Trash2 size={14} />}>
                      删除
                    </Button>
                  </Popconfirm>
                </div>
              </article>
            );
          })}
        </div>
      ) : (
        <div className="materials-empty">
          <Empty
            description={
              searchQuery || selectedType || dateRange
                ? '没有找到匹配的内容'
                : '暂无收藏内容'
            }
            image={Empty.PRESENTED_IMAGE_SIMPLE}
            extra={
              !searchQuery && !selectedType && !dateRange ? (
                <Button type="primary" onClick={() => navigate('/hotspots')}>
                  去热榜总览添加
                </Button>
              ) : (
                <Button
                  onClick={() => {
                    setSelectedType(null);
                    setDateRange(null);
                    setSearchQuery('');
                    setActiveTab('all');
                  }}
                >
                  清除筛选
                </Button>
              )
            }
          >
            {!searchQuery && !selectedType && !dateRange && (
              <Text type="secondary">请在热榜总览或内容详情页点击收藏按钮添加内容</Text>
            )}
          </Empty>
        </div>
      )}

      <Drawer
        title="编辑收藏"
        open={drawerOpen}
        onClose={() => setDrawerOpen(false)}
        onOk={handleSaveEdit}
        width={500}
      >
        <Form form={form} layout="vertical">
          <div style={{ marginBottom: 16 }}>
            <Text strong>标题：</Text>
            <Paragraph>{editingItem?.title}</Paragraph>
          </div>

          <Form.Item label="标签" name="tags">
            <Select
              mode="tags"
              style={{ width: '100%' }}
              placeholder="添加标签（支持自定义）"
              options={[
                { value: '重要', label: '重要' },
                { value: '待阅读', label: '待阅读' },
                { value: '已阅读', label: '已阅读' },
                { value: 'AI', label: 'AI' },
                { value: '科技', label: '科技' },
              ]}
            />
          </Form.Item>

          <Form.Item label="备注" name="remark">
            <TextArea rows={6} placeholder="添加备注说明" />
          </Form.Item>
        </Form>
      </Drawer>
    </div>
  );
};

export default Materials;
