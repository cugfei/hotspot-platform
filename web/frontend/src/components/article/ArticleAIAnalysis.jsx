import { useEffect, useState } from 'react';
import {
  Card,
  Button,
  Tag,
  Spin,
  Empty,
  message,
  Tooltip,
  Typography,
  Divider,
  ConfigProvider,
  Alert,
} from 'antd';
import {
  BulbOutlined,
  ReloadOutlined,
  CheckCircleOutlined,
  ThunderboltOutlined,
  FolderOpenOutlined,
  CheckSquareOutlined,
  AimOutlined,
} from '@ant-design/icons';
import { getArticleAnalysis, analyzeArticle } from '../../services/articles';

const { Text, Paragraph, Title } = Typography;

/**
 * 文章 AI 分析板块
 * - 自动从服务端获取已有分析结果
 * - 支持「重新生成」按钮触发重新分析
 * - 支持收起 / 展开
 * - 最大高度为可视区域 40%
 *
 * 通过 fetchAnalysisFn / analyzeFn 注入不同数据源（默认走热点平台文章，
 * 微信公众号文章可传入 wechat 专属的分析接口）。
 */
export default function ArticleAIAnalysis({
  urlNorm,
  article,
  fetchAnalysisFn = getArticleAnalysis,
  analyzeFn = analyzeArticle,
}) {
  const [loading, setLoading] = useState(false);
  const [regenerating, setRegenerating] = useState(false);
  const [analysis, setAnalysis] = useState(null);
  const [error, setError] = useState(null);
  const [collapsed, setCollapsed] = useState(false);

  // 首次加载时自动获取已有分析
  useEffect(() => {
    if (urlNorm) {
      fetchAnalysis();
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [urlNorm]);

  const hasContent = Boolean(article?.markdown && article?.markdown.length > 80);

  const fetchAnalysis = async () => {
    if (!urlNorm) return;
    setLoading(true);
    setError(null);
    try {
      const res = await fetchAnalysisFn(urlNorm);
      if (res?.success && res?.data) {
        setAnalysis(res.data);
      } else {
        setAnalysis(null);
      }
    } catch (err) {
      setError(err.message || '获取分析结果失败');
    } finally {
      setLoading(false);
    }
  };

  const handleRegenerate = async (force = false) => {
    if (!urlNorm) return;
    setRegenerating(true);
    setError(null);
    try {
      const res = await analyzeFn(urlNorm, {}, { force });
      if (res?.success && res?.data) {
        setAnalysis(res.data);
        message.success(
          res.data.cached ? '分析结果来自缓存' : 'AI 分析已完成！'
        );
      } else if (res?.error) {
        setError(res.error);
        message.error(res.error);
      } else {
        message.error('分析失败，请稍后重试');
      }
    } catch (err) {
      setError(err.message || '分析失败');
      message.error('分析失败：' + (err.message || '未知错误'));
    } finally {
      setRegenerating(false);
    }
  };

  // 渲染工具条上的模型 / token 信息
  const renderMetaTags = () => {
    if (!analysis) return null;
    return (
      <span style={{ display: 'inline-flex', gap: 8, alignItems: 'center' }}>
        {analysis.analysis_mode === 'llm' ? (
          <Tag color="purple" icon={<ThunderboltOutlined />}>
            {analysis.model_used || 'AI 分析'}
          </Tag>
        ) : (
          <Tag color="default" icon={<BulbOutlined />}>
            规则分析
          </Tag>
        )}
        {analysis.tokens != null && (
          <Tag color="blue">~{analysis.tokens} tokens</Tag>
        )}
        {analysis.cached && (
          <Tag color="green" icon={<CheckCircleOutlined />}>
            来自缓存
          </Tag>
        )}
      </span>
    );
  };

  // 渲染摘要
  const renderSummary = () => {
    if (!analysis?.summary) return null;
    return (
      <div style={{ marginBottom: 20 }}>
        <Title level={5} style={{ marginBottom: 12, display: 'flex', alignItems: 'center', gap: 6 }}>
          <FolderOpenOutlined style={{ color: '#722ed1' }} />
          内容摘要
        </Title>
        <Paragraph style={{ marginBottom: 0, color: '#333', whiteSpace: 'pre-wrap' }}>
          {analysis.summary}
        </Paragraph>
      </div>
    );
  };

  // 渲染要点列表（可复用）
  const renderPointList = (title, items, icon, color) => {
    if (!items || items.length === 0) return null;
    return (
      <div style={{ marginBottom: 20 }}>
        <Title level={5} style={{ marginBottom: 12, display: 'flex', alignItems: 'center', gap: 6 }}>
          <span style={{ color }}>{icon}</span>
          {title}
        </Title>
        <ul style={{ margin: 0, paddingLeft: 20, color: '#444' }}>
          {items.map((pt, idx) => (
            <li key={idx} style={{ marginBottom: 8, lineHeight: 1.7 }}>
              {pt}
            </li>
          ))}
        </ul>
      </div>
    );
  };

  // 渲染结论
  const renderConclusion = () => {
    if (!analysis?.conclusion) return null;
    return (
      <div style={{ marginBottom: 20 }}>
        <Title level={5} style={{ marginBottom: 12, display: 'flex', alignItems: 'center', gap: 6 }}>
          <AimOutlined style={{ color: '#52c41a' }} />
          核心结论
        </Title>
        <Paragraph style={{ marginBottom: 0, color: '#333', whiteSpace: 'pre-wrap' }}>
          {analysis.conclusion}
        </Paragraph>
      </div>
    );
  };

  // 主体容器样式（最大 40% 视口高度 + 滚动）
  const bodyStyle = {
    maxHeight: '40vh',
    overflowY: 'auto',
    // 上下 padding 交由段落 margin 控制，避免与 Card body 20px 叠加造成「里外两层」空隙
    padding: '0 4px',
  };

  const contentPanel = (() => {
    if (loading) {
      return (
        <div style={{ textAlign: 'center', padding: '32px 16px' }}>
          <Spin tip="正在读取分析结果..." />
        </div>
      );
    }

    if (error) {
      return (
        <div style={{ padding: '16px 0' }}>
          <Alert type="error" message={error} showIcon />
        </div>
      );
    }

    if (analysis) {
      return (
        <div style={bodyStyle}>
          {renderSummary()}
          {renderPointList(
            '核心观点',
            analysis.key_points,
            <CheckSquareOutlined />,
            '#1890ff'
          )}
          {renderPointList(
            '主要论据',
            analysis.arguments,
            <BulbOutlined />,
            '#fa8c16'
          )}
          {renderConclusion()}
          <Divider style={{ margin: '20px 0 12px' }} />
          <Text type="secondary" style={{ fontSize: 12 }}>
            分析时间：{analysis.updated_at || analysis.created_at || '-'}
          </Text>
        </div>
      );
    }

    // 尚未分析
    return (
      <div style={{ textAlign: 'center', padding: '32px 16px' }}>
        <Empty
          description={
            <span style={{ color: '#666' }}>
              尚未对该文章进行 AI 分析
              {!hasContent && <span style={{ color: '#faad14' }}>（正文内容不足或缺失）</span>}
            </span>
          }
        />
        <div style={{ marginTop: 12 }}>
          <Tooltip title={hasContent ? '立即调用 AI 生成分析' : '需要完整的文章正文'}>
            <Button
              type="primary"
              icon={<BulbOutlined />}
              onClick={() => handleRegenerate(false)}
              disabled={!hasContent}
            >
              立即生成分析
            </Button>
          </Tooltip>
        </div>
      </div>
    );
  })();

  // 收起状态下仅显示摘要提示
  const collapsedSummary = analysis?.summary ? `${analysis.summary.slice(0, 120)}...` : null;

  return (
    <ConfigProvider theme={{ token: { borderRadius: 8 } }}>
      <Card
        style={{
          marginBottom: 32,
          boxShadow: '0 2px 8px rgba(0, 0, 0, 0.04)',
        }}
        title={
          <div style={{ display: 'flex', alignItems: 'center', gap: 10 }}>
            <ThunderboltOutlined style={{ color: '#722ed1', fontSize: 18 }} />
            <span style={{ fontWeight: 600 }}>AI 内容分析</span>
            {renderMetaTags()}
          </div>
        }
        extra={
          <div style={{ display: 'inline-flex', gap: 8 }}>
            <Tooltip title={analysis ? '重新生成（丢弃缓存）' : '生成 AI 分析'}>
              <Button
                size="small"
                icon={<ReloadOutlined />}
                loading={regenerating}
                onClick={() => handleRegenerate(true)}
                disabled={!hasContent}
              >
                {analysis ? '重新生成' : '生成分析'}
              </Button>
            </Tooltip>
            <Button
              size="small"
              type="text"
              onClick={() => setCollapsed(!collapsed)}
            >
              {collapsed ? '展开' : '收起'}
            </Button>
          </div>
        }
        bodyStyle={{ padding: 20 }}
      >
        {collapsed && analysis ? (
          <div style={{ color: '#666', fontSize: 14, lineHeight: 1.7 }}>
            <Text type="secondary">摘要：</Text>
            <Text>{collapsedSummary}</Text>
          </div>
        ) : (
          contentPanel
        )}
      </Card>
    </ConfigProvider>
  );
}
