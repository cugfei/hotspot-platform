import { Input, Select, Segmented, DatePicker, Space } from 'antd';
import { Search } from 'lucide-react';

const { RangePicker } = DatePicker;

/**
 * 文章浏览筛选条：关键词 / 状态 / 日期 / 排序 / 分组方式。
 * 纯受控组件，所有状态由父级（WeChat）持有。
 */
export default function ArticleFilterBar({
  keyword,
  onKeywordChange,
  status,
  onStatusChange,
  datePreset,
  onDatePresetChange,
  dateRange,
  onDateRangeChange,
  sort,
  onSortChange,
  groupBy,
  onGroupByChange,
  resultCount,
}) {
  return (
    <div className="wechat-filter-bar">
      <Space wrap size={[8, 8]}>
        <Input
          allowClear
          prefix={<Search size={14} />}
          placeholder="搜索文章标题"
          value={keyword}
          onChange={(e) => onKeywordChange(e.target.value)}
          style={{ width: 200 }}
        />
        <Select
          value={status}
          onChange={onStatusChange}
          style={{ width: 120 }}
          options={[
            { value: '', label: '全部状态' },
            { value: 'has_content', label: '有正文' },
            { value: 'no_content', label: '无正文' },
            { value: 'favorite', label: '已收藏' },
          ]}
        />
        <Segmented
          value={datePreset}
          onChange={(v) => {
            onDatePresetChange(v);
            if (v !== 'custom') onDateRangeChange(null);
          }}
          options={[
            { label: '全部日期', value: 'all' },
            { label: '今天', value: 'today' },
            { label: '本周', value: 'week' },
            { label: '本月', value: 'month' },
            { label: '自定义', value: 'custom' },
          ]}
        />
        {datePreset === 'custom' && (
          <RangePicker value={dateRange} onChange={onDateRangeChange} />
        )}
        <Select
          value={sort}
          onChange={onSortChange}
          style={{ width: 130 }}
          options={[
            { value: 'newest', label: '最新发布' },
            { value: 'oldest', label: '最早发布' },
            { value: 'fetch', label: '最近抓取' },
          ]}
        />
        <Segmented
          value={groupBy}
          onChange={onGroupByChange}
          options={[
            { label: '平铺列表', value: 'flat' },
            { label: '按公众号', value: 'mp' },
            { label: '按日期', value: 'date' },
          ]}
        />
        <span className="wechat-result-count">共 {resultCount} 篇</span>
      </Space>
    </div>
  );
}
