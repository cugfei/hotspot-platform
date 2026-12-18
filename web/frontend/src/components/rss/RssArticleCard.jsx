import { Star, CheckSquare, Square, ExternalLink } from 'lucide-react';

/** 从 Markdown 正文中提取第一张图片作为卡片封面（无则返回空，退化为纯文字卡片） */
function extractFirstImage(md) {
  if (!md) return '';
  const m = String(md).match(/!\[[^\]]*\]\(([^)\s]+)/);
  return m ? m[1] : '';
}

/**
 * RSS 文章卡片：复刻微信公众号文章卡片视觉（圆角、悬停上浮 + 阴影、封面可选、
 * 标题两行截断、元信息灰字、摘要两行截断），同时保留 RSS 专属能力：
 * 多选勾选、收藏星、复制平台链接、未读/已读/已抓取态、已选描边。
 *
 * 视觉与 WeChat 浏览页的 .wechat-article-card 对齐，仅多出左侧勾选与右侧复制链接。
 */
export default function RssArticleCard({
  article,
  summary,
  dateText,
  read,
  selected,
  fav,
  onOpen,
  onToggleSelect,
  onToggleFav,
  onCopyLink,
}) {
  const cover = extractFirstImage(article.content || article.summary || '');

  return (
    <div
      className={
        'rss-article-item' +
        (read ? ' is-read' : ' is-unread') +
        (selected ? ' is-selected' : '')
      }
      onClick={() => onOpen(article)}
      role="article"
      tabIndex={0}
      onKeyDown={(e) => e.key === 'Enter' && onOpen(article)}
    >
      <span
        className="rss-article-check"
        onClick={(e) => {
          e.stopPropagation();
          onToggleSelect(article.id);
        }}
        role="checkbox"
        aria-checked={selected}
        aria-label="选择文章"
      >
        {selected ? (
          <CheckSquare size={16} color="#C8102E" />
        ) : (
          <Square size={16} color="rgba(0,0,0,0.35)" />
        )}
      </span>

      {cover && (
        <img className="rss-article-cover" src={cover} alt="" loading="lazy" />
      )}

      <div className="rss-article-main">
        <div className="rss-article-title" title={article.title}>
          {article.title}
        </div>
        <div className="rss-article-meta">
          {article.feed_name && (
            <span className="rss-article-feed">{article.feed_name}</span>
          )}
          {article.feed_name && <span className="rss-dot">·</span>}
          <span className="rss-article-date">{dateText}</span>
          {read && <span className="rss-tag rss-tag-read">已读</span>}
          {article.has_content ? (
            <span className="rss-tag rss-tag-has">已抓取正文</span>
          ) : (
            <span className="rss-tag">未抓取</span>
          )}
          <span
            className={'rss-fav' + (fav ? ' is-fav' : '')}
            onClick={(e) => {
              e.stopPropagation();
              onToggleFav(article);
            }}
            role="button"
            aria-label="收藏"
            title={fav ? '取消收藏' : '收藏'}
          >
            <Star size={15} fill={fav ? '#E0A100' : 'none'} />
          </span>
        </div>
        <div className="rss-article-summary">{summary}</div>
      </div>

      <span
        className="rss-article-copy"
        onClick={(e) => {
          e.stopPropagation();
          onCopyLink(article);
        }}
        role="button"
        aria-label="复制平台链接"
        title="复制平台链接"
      >
        <ExternalLink size={16} />
      </span>
    </div>
  );
}
