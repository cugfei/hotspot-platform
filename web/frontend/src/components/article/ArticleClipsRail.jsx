import { useState } from 'react';
import { useFavorites } from '../../contexts/FavoritesContext';
import { Bookmark, Trash2, ExternalLink, Crosshair } from 'lucide-react';

/**
 * 单个素材条目：摘录（长文截断/展开）、标签、来源、定位原文、删除。
 */
function ClipItem({ clip, onLocate, onDelete }) {
  const [expanded, setExpanded] = useState(false);
  // 摘录较长时（CJK 约 3 行）才显示展开/收起
  const isLong = (clip.excerpt || '').length > 60;

  return (
    <li className="clip-item">
      <p className={`clip-excerpt${expanded ? '' : ' clamped'}`}>{clip.excerpt}</p>
      {isLong && (
        <button
          type="button"
          className="clip-expand"
          aria-expanded={expanded}
          onClick={() => setExpanded((v) => !v)}
        >
          {expanded ? '收起' : '展开'}
        </button>
      )}

      {clip.tags?.length > 0 && (
        <div className="clip-tags">
          {clip.tags.map((t) => (
            <span key={t} className="clip-tag">{t}</span>
          ))}
        </div>
      )}

      <div className="clip-actions">
        {clip.url && (
          <a href={clip.url} target="_blank" rel="noopener noreferrer" className="clip-link">
            <ExternalLink size={12} /> 来源
          </a>
        )}
        {onLocate && (
          <button
            type="button"
            className="clip-locate"
            aria-label={`在正文中定位：${clip.excerpt?.slice(0, 20) || ''}`}
            onClick={() => onLocate(clip)}
          >
            <Crosshair size={12} /> 定位
          </button>
        )}
        <button
          type="button"
          className="clip-del"
          aria-label={`删除片段：${clip.excerpt?.slice(0, 20) || ''}`}
          onClick={() => onDelete?.(clip)}
        >
          <Trash2 size={12} /> 删除
        </button>
      </div>
    </li>
  );
}

/**
 * 详情页左栏「本文素材摘录」工作台：
 * 列出当前文章已收藏为素材片段（clip）的内容，可展开、定位原文、删除、跳转来源。
 */
export default function ArticleClipsRail({ sourceUrl, sourceTitle, onLocate, onDelete }) {
  const { favorites } = useFavorites();
  const clips = (favorites || []).filter(
    (f) => f.type === 'clip' && f.sourceUrl === sourceUrl,
  );

  return (
    <div className="clips-rail-inner">
      <div className="clips-rail-title">
        <Bookmark size={15} />
        <span>本文素材</span>
        <span className="clips-rail-count">{clips.length}</span>
      </div>

      {clips.length === 0 ? (
        <div className="clips-rail-empty">
          <Bookmark size={28} className="clips-rail-empty-icon" />
          <p>选中正文任意片段</p>
          <p>即可收藏为素材</p>
        </div>
      ) : (
        <ul className="clip-list">
          {clips.map((c) => (
            <ClipItem key={c.id} clip={c} onLocate={onLocate} onDelete={onDelete} />
          ))}
        </ul>
      )}
    </div>
  );
}
