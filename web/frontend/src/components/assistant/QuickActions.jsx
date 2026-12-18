import { memo, useCallback, useMemo } from 'react';
import { Tag } from 'antd';
import {
  TrendingUp,
  Search,
  BarChart3,
  Star,
  Zap,
  Globe,
  Newspaper,
  Clock,
  ArrowRight,
  BookOpen,
  Lightbulb,
  PenLine,
  MessagesSquare,
  BookmarkCheck,
  Rss,
} from 'lucide-react';
import './QuickActions.css';

// 后端下发的 icon 标识 -> 图标组件映射
const ICON_MAP = {
  trending: TrendingUp,
  search: Search,
  chart: BarChart3,
  star: Star,
  zap: Zap,
  globe: Globe,
  news: Newspaper,
  clock: Clock,
  book: BookOpen,
  wechat: MessagesSquare,
  bookmark: BookmarkCheck,
  rss: Rss,
};

const renderIcon = (name) => {
  const Cmp = ICON_MAP[name] || BookOpen;
  return <Cmp size={16} />;
};

/**
 * 快捷查询预设组件
 * 提供常用查询的快捷按钮，点击后自动填充并发送消息
 *
 * 设计目标：整理出「合适的提问方式」，降低意图识别失败率。
 * - 按能力维度分组，让用户一眼知道助手能做什么
 * - 顶部提问小贴士，引导用完整句子描述需求
 *
 * 数据来源（重要）：
 *   快捷问答优先使用后端 /config/agent/public 下发的 quickActions。
 *   后端会依据各数据源的真实可用性做过滤——例如某个公众号/RSS 源尚未接入
 *   或精选文章数量过少时，相关问题不会下发。这样可以避免出现
 *   「问题里写着某信源，但系统里根本没有该数据，点了必然空结果」的情况。
 *   仅在后端未返回时才回落到内置默认列表。
 */
const QuickActions = memo(({ onSelect, writingExamples, quickActions: remoteActions, dataStatus }) => {
  const handleActionClick = useCallback((action) => {
    if (onSelect && typeof onSelect === 'function') {
      onSelect(action.text);
    }
  }, [onSelect]);

  // 兜底列表：仅在后端未下发时使用。
  // 刻意保持精简且只含最稳妥的问题——真正的完整列表由后端按数据可用性下发。
  const FALLBACK_ACTIONS = [
    {
      id: 'today-hot',
      category: '热榜与趋势',
      text: '今天最热的10条新闻是什么？请按热度排序，简要说明每条的核心内容',
      icon: <TrendingUp size={16} />,
      description: '查看各平台热门话题排行',
      tag: '热门',
      color: '#B5483A',
    },
    {
      id: 'trend-summary',
      category: '热榜与趋势',
      text: '总结当前的整体热点趋势，包括主要事件和值得关注的方向',
      icon: <BarChart3 size={16} />,
      description: '趋势分析与数据汇总',
      tag: '分析',
      color: '#3FA66A',
    },
    {
      id: 'kb-general',
      category: '知识库问答',
      text: '知识库中近期有哪些值得关注的报道？请总结主要观点',
      icon: <BookOpen size={16} />,
      description: '跨来源检索并归纳观点',
      tag: '知识库',
      color: '#C2683F',
    },
  ];

  // 优先使用后端下发（已按真实数据可用性过滤）
  const quickActions = useMemo(() => {
    if (Array.isArray(remoteActions) && remoteActions.length) {
      return remoteActions
        .filter((a) => a && a.text)
        .map((a) => ({
          id: a.id || a.text,
          category: a.category || '推荐提问',
          text: a.text,
          icon: renderIcon(a.icon),
          description: a.description || '',
          tag: a.tag || '',
          color: a.color || '#C2683F',
        }));
    }
    return FALLBACK_ACTIONS;
  }, [remoteActions]);

  // 写稿辅助分组：优先采用后端下发的示例问题（普通用户可见），缺省时使用内置默认
  const DEFAULT_WRITING_EXAMPLES = [
    '帮我找今天适合做电视新闻报道的热点',
    '给我一个关于近期AI监管热点的报道选题角度',
    '这个热点适合做成短视频脚本吗？给个思路',
    '帮我梳理某地防汛话题的内容框架',
  ];
  const writingExampleList =
    Array.isArray(writingExamples) && writingExamples.length
      ? writingExamples
      : DEFAULT_WRITING_EXAMPLES;
  const writingActions = writingExampleList
    .filter((text) => text && String(text).trim())
    .map((text, i) => ({
      id: `writing-${i}`,
      category: '写稿辅助',
      text: String(text).trim(),
      icon: <PenLine size={16} />,
      description: '获取选题角度、内容框架与切入方式',
      tag: '写稿',
      color: '#C2683F',
    }));

  // 合并：写稿辅助置顶，其余分组（知识库问答 / 热榜与趋势）保留
  const allActions = [...writingActions, ...quickActions];

  // 提问贴士示例句：动态取自后端下发（已经信源可用性 + KB 检索预检过滤）
  // 的第一条快捷问题，保证「示例即示例可答」，杜绝照抄示例却得到
  // 「知识库中暂未检索到」的矛盾；后端未下发时回落内置通用示例。
  const tipExample =
    (quickActions[0] && quickActions[0].text) ||
    '知识库中近期有哪些值得关注的报道？请总结主要观点';

  // 按分类分组，保持声明顺序
  const groupedActions = useMemo(() => {
    const map = new Map();
    for (const action of allActions) {
      if (!map.has(action.category)) map.set(action.category, []);
      map.get(action.category).push(action);
    }
    return Array.from(map.entries());
  }, [allActions, writingExampleList]);

  return (
    <div className="quick-actions">
      {/* 提问方式小贴士 */}
      <div className="quick-actions-tip">
        <Lightbulb size={15} className="quick-actions-tip-icon" />
        <span className="quick-actions-tip-text">
          提问小贴士：用<strong>完整句子</strong>描述你想了解的内容，助手会自动从
          <strong>知识库</strong>、<strong>实时热榜</strong>、<strong>微信公众号</strong>（含自选精选文章）、<strong>RSS 订阅</strong>中检索答案。
          例如：<em>“{tipExample}”</em>
        </span>
      </div>

      {/* 数据时效说明：明确各来源数据截止日期，避免用户对「今天」类提问产生误解 */}
      {dataStatus && (dataStatus.hotspot_latest || dataStatus.rss_latest || dataStatus.wechat_latest) && (
        <div className="quick-actions-datastatus">
          <Clock size={13} className="quick-actions-datastatus-icon" />
          <span>
            数据截止：
            {dataStatus.hotspot_latest ? `热榜 ${dataStatus.hotspot_latest}` : ''}
            {dataStatus.rss_latest ? ` · RSS ${dataStatus.rss_latest}` : ''}
            {dataStatus.wechat_latest ? ` · 公众号 ${dataStatus.wechat_latest}` : ''}
            {/* 各公众号自身日期：当其滞后时单独列出，避免用全源总日期掩盖个别号停更 */}
            {Array.isArray(dataStatus.wechat_accounts) &&
              dataStatus.wechat_accounts
                .filter((a) => a && a.latest && (a.lag_days == null || a.lag_days > 1))
                .map((a) => (
                  <span key={a.account}>
                    {` · ${a.account} ${a.latest}`}
                    {a.lag_days != null && a.lag_days > 1 ? `（滞后${a.lag_days}天）` : ''}
                  </span>
                ))}
          </span>
        </div>
      )}

      <div className="quick-actions-header">
        <div className="quick-actions-header-left">
          <span className="quick-actions-title">试试这样提问</span>
          <span className="quick-actions-subtitle">选择一个开始对话</span>
        </div>
        <ArrowRight size={14} className="quick-actions-arrow" />
      </div>

      {groupedActions.map(([category, items]) => (
        <div className="quick-action-category" key={category}>
          <div className="quick-action-category-title">{category}</div>
          <div className="quick-actions-grid">
            {items.map((action) => (
              <div
                key={action.id}
                className="quick-action-item"
                onClick={() => handleActionClick(action)}
                role="button"
                tabIndex={0}
                onKeyDown={(e) => {
                  if (e.key === 'Enter' || e.key === ' ') {
                    e.preventDefault();
                    handleActionClick(action);
                  }
                }}
              >
                <div
                  className="quick-action-icon"
                  style={{ background: `linear-gradient(135deg, ${action.color}dd, ${action.color})` }}
                >
                  {action.icon}
                </div>

                <div className="quick-action-content">
                  <div className="quick-action-text">{action.text}</div>
                  <div className="quick-action-description">{action.description}</div>
                </div>

                <Tag
                  className="quick-action-tag"
                  style={{
                    borderColor: action.color + '40',
                    color: action.color,
                    background: action.color + '12',
                  }}
                >
                  {action.tag}
                </Tag>
              </div>
            ))}
          </div>
        </div>
      ))}
    </div>
  );
});

QuickActions.displayName = 'QuickActions';
export default QuickActions;
