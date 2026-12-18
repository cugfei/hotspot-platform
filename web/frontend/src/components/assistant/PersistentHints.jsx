import { useState, useEffect, Fragment } from 'react';
import { Lightbulb, ChevronDown, ChevronUp, X } from 'lucide-react';
import QuickActions from './QuickActions';
import './PersistentHints.css';

/**
 * 对话进行中的常驻提示条
 * - 开始提问后仍固定在消息列表顶部，始终提示「可以怎样问」（吸顶常驻，不遮挡回答）
 * - 点击展开为从顶部滑下的浮层抽屉：全屏遮罩 + 顶部抽屉，点遮罩 / 关闭按钮 / Esc 关闭
 * - 浮层用 position:fixed 覆盖视口，完全不占正文空间，避免遮挡回答
 */
const PersistentHints = ({ onSelect, writingExamples, quickActions, dataStatus, defaultExpanded = false }) => {
  const [expanded, setExpanded] = useState(defaultExpanded);

  // 展开时支持 Esc 关闭 + 锁定页面滚动
  useEffect(() => {
    if (!expanded) return;
    const onKey = (e) => {
      if (e.key === 'Escape') setExpanded(false);
    };
    document.addEventListener('keydown', onKey);
    const prevOverflow = document.body.style.overflow;
    document.body.style.overflow = 'hidden';
    return () => {
      document.removeEventListener('keydown', onKey);
      document.body.style.overflow = prevOverflow;
    };
  }, [expanded]);

  return (
    <Fragment>
      <button
        type="button"
        className="persistent-hints-bar"
        onClick={() => setExpanded((v) => !v)}
        aria-expanded={expanded}
        aria-label={expanded ? '收起提问灵感' : '展开提问灵感'}
      >
        <span className="persistent-hints-bar-icon">
          <Lightbulb size={15} />
        </span>
        <span className="persistent-hints-bar-title">试试这样问</span>
        <span className="persistent-hints-bar-sub">{expanded ? '点击收起' : '随时唤起提问灵感'}</span>
        <span className="persistent-hints-bar-chevron">
          {expanded ? <ChevronUp size={16} /> : <ChevronDown size={16} />}
        </span>
      </button>

      {expanded && (
        <div
          className="persistent-hints-overlay"
          onClick={() => setExpanded(false)}
          role="presentation"
        >
          <div
            className="persistent-hints-drawer"
            role="dialog"
            aria-modal="true"
            aria-label="提问灵感面板"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="persistent-hints-drawer-head">
              <span className="persistent-hints-drawer-title">
                <Lightbulb size={15} />
                试试这样问
              </span>
              <button
                type="button"
                className="persistent-hints-drawer-close"
                onClick={() => setExpanded(false)}
                aria-label="关闭面板"
              >
                <X size={16} />
              </button>
            </div>
            <div className="persistent-hints-panel-body">
              <QuickActions
                onSelect={(payload) => { onSelect(payload); setExpanded(false); }}
                writingExamples={writingExamples}
                quickActions={quickActions}
                dataStatus={dataStatus}
              />
            </div>
          </div>
        </div>
      )}
    </Fragment>
  );
};

export default PersistentHints;
