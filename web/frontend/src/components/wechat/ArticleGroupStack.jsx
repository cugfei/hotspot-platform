import { Collapse, Tag, Empty } from 'antd';

/**
 * 可折叠分组叠放容器：按公众号或按日期把文章聚合为手风琴分组。
 * groups: [{ key, label, count, items: [] }]
 * renderItem: (article) => ReactNode
 */
export default function ArticleGroupStack({ groups, renderItem, emptyText = '暂无文章', forceExpand = false }) {
  if (!groups || groups.length === 0) {
    return <Empty description={emptyText} style={{ marginTop: 48 }} />;
  }
  const items = groups.map((g) => ({
    key: g.key,
    label: (
      <span className="wechat-group-label">
        <span>{g.label}</span>
        <Tag color="blue" style={{ marginLeft: 8 }}>
          {g.count}
        </Tag>
      </span>
    ),
    children: <div className="wechat-group-items">{g.items.map((it) => renderItem(it))}</div>,
  }));
  // forceExpand：始终展开全部分组（受控），用于 RSS 按日期分组，避免分页切换时新分组收起。
  // 默认（非受控）保留微信原有可折叠交互。
  return (
    <Collapse
      className="wechat-group-stack"
      items={items}
      {...(forceExpand
        ? { activeKey: groups.map((g) => g.key), onChange: () => {} }
        : { defaultActiveKey: groups.map((g) => g.key) })}
    />
  );
}
