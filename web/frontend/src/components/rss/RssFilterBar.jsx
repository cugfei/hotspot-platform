import { useState, useEffect } from 'react';
import { Input, Select, Space, Radio } from 'antd';
import { Search } from 'lucide-react';

const PLATFORM = 'RSS';

const STATUS_OPTIONS = [
  { value: 'all', label: '全部文章' },
  { value: 'has_content', label: '已抓取正文' },
  { value: 'no_content', label: '未抓取' },
];

const SORT_OPTIONS = [
  { value: 'newest', label: '最新' },
  { value: 'oldest', label: '最早' },
];

/**
 * RSS 列表筛选条：关键词搜索、正文状态、排序、只看收藏、只看未读。
 * 来源选择已迁移至左侧订阅源列表（多选，对齐微信公众号筛选条，无来源下拉）。
 */
const RssFilterBar = ({
  status,
  onStatusChange,
  sort,
  onSortChange,
  searchText,
  onSearchChange,
  onlyFav,
  onOnlyFavChange,
  unreadOnly,
  onUnreadOnlyChange,
  resultCount,
}) => {
  const [localSearch, setLocalSearch] = useState(searchText || '');
  useEffect(() => setLocalSearch(searchText || ''), [searchText]);

  return (
    <Space size={8} wrap style={{ rowGap: 8, alignItems: 'center' }}>
      <Input
        allowClear
        prefix={<Search size={14} />}
        placeholder="搜索标题/摘要"
        value={localSearch}
        onChange={(e) => setLocalSearch(e.target.value)}
        onBlur={() => onSearchChange(localSearch)}
        onPressEnter={() => onSearchChange(localSearch)}
        style={{ width: 200 }}
      />
      <Select value={status} onChange={onStatusChange} style={{ width: 130 }} options={STATUS_OPTIONS} />
      <Select value={sort} onChange={onSortChange} style={{ width: 110 }} options={SORT_OPTIONS} />
      <Radio.Group value={onlyFav ? 'fav' : 'all'} onChange={(e) => onOnlyFavChange(e.target.value === 'fav')}>
        <Radio.Button value="all">全部</Radio.Button>
        <Radio.Button value="fav">只看收藏</Radio.Button>
      </Radio.Group>
      <Radio.Group value={unreadOnly ? 'unread' : 'all'} onChange={(e) => onUnreadOnlyChange(e.target.value === 'unread')}>
        <Radio.Button value="all">全部</Radio.Button>
        <Radio.Button value="unread">只看未读</Radio.Button>
      </Radio.Group>
      {typeof resultCount === 'number' && (
        <span style={{ color: 'rgba(0,0,0,0.45)', fontSize: 12 }}>共 {resultCount} 篇</span>
      )}
    </Space>
  );
};

export default RssFilterBar;
