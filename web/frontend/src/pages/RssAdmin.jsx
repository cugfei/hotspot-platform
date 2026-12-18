/**
 * RSS 订阅管理：以 iframe 嵌入独立的 RSS 控制台（/rss）。
 * 注意：iframe 仅占据平台「内容区」（右侧、顶栏之下），
 * 侧边栏与顶栏始终保留，因此点击后不会"跳出平台"。
 */
export default function RssAdmin() {
  return (
    <div
      style={{
        // 抵消 .app-main 的 padding，使 iframe 填满内容区（右邻侧边栏、下接顶栏）
        height: 'calc(100vh - 64px)',
        margin: '-24px -28px -40px',
        overflow: 'hidden',
        background: '#fff',
        borderRadius: 12,
      }}
    >
      <iframe
        src="/rss/"
        title="RSS 订阅管理"
        style={{ width: '100%', height: '100%', border: 'none', display: 'block' }}
      />
    </div>
  );
}
