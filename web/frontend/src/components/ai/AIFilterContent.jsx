/**
 * AI 筛选内容配置（嵌入 AI 智能配置页的「AI 筛选内容」标签页）
 * - 编辑兴趣描述（ai_interests.txt）
 * - 查看当前标签 + 来源 hash + 重新提取
 * - 试筛选预览
 * 阈值（min_score / batch_size 等）由同页「AI 筛选参数」标签页管理，此处不再重复。
 */
import { useState, useEffect, useCallback } from 'react';
import {
  Card,
  Input,
  Button,
  Space,
  Tag,
  Typography,
  Divider,
  Spin,
  List,
  Empty,
  Alert,
  Tooltip,
  message,
  Segmented,
} from 'antd';
import {
  RedoOutlined,
  TagsOutlined,
  FileTextOutlined,
  ExperimentOutlined,
  SaveOutlined,
  ReloadOutlined,
} from '@ant-design/icons';
import {
  getInterests,
  saveInterests,
  getAITags,
  extractAITags,
  classifyTitles,
} from '../../services/aiFilter';

const { Text, Paragraph } = Typography;
const { TextArea } = Input;

// 从 localStorage 读取当前登录用户（与 api.js 注入一致）
function getCurrentUser() {
  try {
    const raw = localStorage.getItem('trendradar_user');
    if (raw) return JSON.parse(raw) || {};
  } catch (e) {
    console.error('读取当前用户失败', e);
  }
  return {};
}

export default function AIFilterContent() {
  const me = getCurrentUser();
  const isSuper = me.role === 'super_admin';
  const myUsername = me.username || '';

  // scope: 'user' 个人文件 | 'general' 通用模板（仅超管）
  const [scope, setScope] = useState('user');
  // 超管可指定其他用户（仅 scope='user' 时生效）
  const [targetUsername, setTargetUsername] = useState('');

  const [interests, setInterests] = useState('');
  const [interestsOriginal, setInterestsOriginal] = useState('');
  const [interestsPersonalized, setInterestsPersonalized] = useState(false);
  const [loadingInterests, setLoadingInterests] = useState(false);
  const [savingInterests, setSavingInterests] = useState(false);

  const [tags, setTags] = useState([]);
  const [tagsHash, setTagsHash] = useState(null);
  const [tagsExtractedAt, setTagsExtractedAt] = useState(null);
  const [loadingTags, setLoadingTags] = useState(false);
  const [extracting, setExtracting] = useState(false);

  const [testInput, setTestInput] = useState('');
  const [testLoading, setTestLoading] = useState(false);
  const [testResult, setTestResult] = useState(null);

  const loadInterests = useCallback(async () => {
    setLoadingInterests(true);
    try {
      const res = await getInterests({
        scope,
        targetUsername: isSuper && scope === 'user' ? targetUsername || undefined : undefined,
      });
      if (res?.success) {
        setInterests(res.data?.content || '');
        setInterestsOriginal(res.data?.content || '');
        setInterestsPersonalized(Boolean(res.data?.is_personalized));
      }
    } catch (e) {
      console.error('加载兴趣描述失败', e);
    } finally {
      setLoadingInterests(false);
    }
  }, [scope]);

  const loadTags = useCallback(async () => {
    setLoadingTags(true);
    try {
      const res = await getAITags({ username: scope === 'user' ? myUsername : undefined });
      if (res?.success && res.data) {
        setTags(res.data.tags || []);
        setTagsHash(res.data.hash || null);
        setTagsExtractedAt(res.data.extracted_at || null);
      }
    } catch (e) {
      console.error('加载标签失败', e);
    } finally {
      setLoadingTags(false);
    }
  }, [scope, myUsername]);

  useEffect(() => {
    loadInterests();
    loadTags();
  }, [loadInterests, loadTags]);

  const handleSaveInterests = async () => {
    setSavingInterests(true);
    try {
      const res = await saveInterests(interests, {
        scope,
        targetUsername: isSuper && scope === 'user' ? targetUsername || undefined : undefined,
      });
      if (res?.success) {
        message.success('兴趣描述已保存，建议点击「重新提取标签」更新分组');
        setInterestsOriginal(interests);
        setInterestsPersonalized(true);
        loadTags();
      } else {
        message.error(res?.message || '保存失败');
      }
    } catch (e) {
      message.error('保存失败：' + (e?.response?.data?.detail || e.message));
    } finally {
      setSavingInterests(false);
    }
  };

  const handleResetInterests = () => {
    if (scope === 'general' && !isSuper) return;
    setInterests(interestsOriginal);
  };

  const handleExtract = async () => {
    setExtracting(true);
    try {
      const res = await extractAITags({
        scope,
        targetUsername: isSuper && scope === 'user' ? targetUsername || undefined : undefined,
      });
      if (res?.success) {
        message.success(res.message || '标签已重新提取');
        setTags(res.data?.tags || []);
        setTagsHash(res.data?.hash || null);
        setTagsExtractedAt(res.data?.extracted_at || null);
      } else {
        message.error(res?.message || '提取失败');
      }
    } catch (e) {
      message.error('提取失败：' + (e?.response?.data?.detail || e.message));
    } finally {
      setExtracting(false);
    }
  };

  const handleTest = async () => {
    const lines = testInput
      .split('\n')
      .map((l) => l.trim())
      .filter(Boolean);
    if (lines.length === 0) {
      message.warning('请先输入至少一个标题');
      return;
    }
    setTestLoading(true);
    setTestResult(null);
    try {
      const titles = lines.map((title) => ({ title, source: '试筛选' }));
      const res = await classifyTitles(titles, {
        interests: interests || undefined,
        username: scope === 'user' ? myUsername : undefined,
      });
      if (res?.success) {
        setTestResult(res.data);
      } else {
        message.error(res?.message || '试筛选失败');
      }
    } catch (e) {
      message.error('试筛选失败：' + (e?.response?.data?.detail || e.message));
    } finally {
      setTestLoading(false);
    }
  };

  // 试筛选结果：把 results 映射回标题与标签名
  const renderTestResult = () => {
    if (!testResult) return null;
    const tagMap = {};
    (testResult.tags || []).forEach((t) => {
      tagMap[t.id] = t.tag;
    });
    const lines = testInput
      .split('\n')
      .map((l) => l.trim())
      .filter(Boolean);
    const matchedIdx = new Set();
    const items = (testResult.results || []).map((r) => {
      matchedIdx.add(r.news_item_id);
      return {
        title: lines[r.news_item_id] || '(未知标题)',
        tag: tagMap[r.tag_id] || '未分类',
        score: r.relevance_score,
      };
    });
    const unmatched = lines
      .map((title, i) => ({ title, i }))
      .filter((x) => !matchedIdx.has(x.i))
      .map((x) => ({ title: x.title, tag: '未匹配', score: null }));

    return (
      <div style={{ marginTop: 12 }}>
        <Alert
          type="info"
          showIcon
          style={{ marginBottom: 12 }}
          message={`匹配 ${items.length} 条 · 未匹配 ${unmatched.length} 条 · 共 ${testResult.tags?.length || 0} 个标签`}
        />
        <List
          size="small"
          bordered
          dataSource={[...items, ...unmatched]}
          renderItem={(it) => (
            <List.Item>
              <Space style={{ width: '100%', justifyContent: 'space-between' }} wrap>
                <Text style={{ maxWidth: '70%' }}>{it.title}</Text>
                <Space>
                  <Tag color={it.tag === '未匹配' ? 'default' : 'blue'}>{it.tag}</Tag>
                  {it.score != null && (
                    <Tag color={it.score >= 0.8 ? 'green' : it.score >= 0.6 ? 'gold' : 'default'}>
                      匹配度 {it.score.toFixed(2)}
                    </Tag>
                  )}
                </Space>
              </Space>
            </List.Item>
          )}
        />
      </div>
    );
  };

  return (
    <Spin spinning={loadingInterests || loadingTags}>
      {/* 兴趣描述编辑 */}
      <div>
        <Space align="center" wrap>
          <FileTextOutlined />
          <Text strong>兴趣描述</Text>
          <Segmented
            value={scope}
            onChange={(v) => {
              setScope(v);
              if (v === 'general') setTargetUsername('');
            }}
            options={[
              { label: '我的文件', value: 'user' },
              { label: '通用模板', value: 'general' },
            ]}
          />
          {isSuper && scope === 'user' && (
            <Input
              size="small"
              placeholder="指定用户（超管可编辑他人文件）"
              value={targetUsername}
              onChange={(e) => setTargetUsername(e.target.value)}
              style={{ width: 220 }}
            />
          )}
        </Space>
        <Paragraph type="secondary" style={{ fontSize: 12, marginTop: 4 }}>
          {scope === 'general'
            ? isSuper
              ? '正在编辑通用模板：所有用户首次使用的默认兴趣描述，仅超级管理员可写。'
              : '正在查看通用模板（只读）：所有用户首次使用的默认兴趣描述，仅超级管理员可编辑。'
            : '描述你关注的内容主题，AI 将据此提取标签并对热榜分组。修改后建议重新提取标签。'}
        </Paragraph>
        {scope === 'user' && !interestsPersonalized && (
          <Alert
            type="info"
            showIcon
            style={{ marginBottom: 8 }}
            message="当前使用通用模板默认内容，保存后即生成你的个性化文件"
          />
        )}
        {scope === 'general' && !isSuper && (
          <Alert
            type="info"
            showIcon
            style={{ marginBottom: 8 }}
            message="通用模板为共享默认配置，仅超级管理员可编辑；你可在「我的文件」中保存后生成个性化版本。"
          />
        )}
        <TextArea
          rows={7}
          value={interests}
          onChange={(e) => setInterests(e.target.value)}
          placeholder="例如：&#10;科技创新与人工智能&#10;国际时政与宏观经济&#10;民生与社会热点"
          style={{ maxWidth: 720 }}
          disabled={scope === 'general' && !isSuper}
        />
        <Space style={{ marginTop: 8 }}>
          <Button
            type="primary"
            icon={<SaveOutlined />}
            loading={savingInterests}
            disabled={scope === 'general' && !isSuper}
            onClick={handleSaveInterests}
          >
            保存
          </Button>
          <Button
            icon={<ReloadOutlined />}
            disabled={interests === interestsOriginal || (scope === 'general' && !isSuper)}
            onClick={handleResetInterests}
          >
            重置
          </Button>
        </Space>
      </div>

      <Divider />

      {/* 标签概览 */}
      <div>
        <Space align="center" wrap>
          <TagsOutlined />
          <Text strong>当前标签</Text>
          {tagsHash && (
            <Tooltip title="标签来源 hash（兴趣内容未变则复用缓存）">
              <Tag>{tagsHash.slice(0, 24)}…</Tag>
            </Tooltip>
          )}
          {tagsExtractedAt && (
            <Text type="secondary" style={{ fontSize: 12 }}>
              提取于 {tagsExtractedAt.replace('T', ' ').slice(0, 19)}
            </Text>
          )}
          <Button
            type="link"
            icon={<RedoOutlined />}
            loading={extracting}
            disabled={scope === 'general' && !isSuper}
            onClick={handleExtract}
          >
            重新提取标签
          </Button>
        </Space>
        <div style={{ marginTop: 12, minHeight: 40 }}>
          {tags.length === 0 ? (
            <Empty
              image={Empty.PRESENTED_IMAGE_SIMPLE}
              description="暂无标签，点击「重新提取标签」生成"
            />
          ) : (
            <Space size={[8, 8]} wrap>
              {tags.map((t, i) => (
                <Tooltip key={i} title={t.description || t.tag}>
                  <Tag color="blue" style={{ fontSize: 13, padding: '2px 10px' }}>
                    {t.tag}
                  </Tag>
                </Tooltip>
              ))}
            </Space>
          )}
        </div>
      </div>

      <Divider />

      {/* 试筛选预览 */}
      <div>
        <Space align="center">
          <ExperimentOutlined />
          <Text strong>试筛选预览</Text>
        </Space>
        <Paragraph type="secondary" style={{ fontSize: 12, marginTop: 4 }}>
          输入若干标题（每行一个），预览 AI 分组与相关度评分。
        </Paragraph>
        <TextArea
          rows={5}
          value={testInput}
          onChange={(e) => setTestInput(e.target.value)}
          placeholder={'每行一个标题，例如：&#10;国产大模型发布最新版本&#10;某国央行宣布加息&#10;城市暴雨预警升级'}
          style={{ maxWidth: 720 }}
        />
        <Button
          type="primary"
          icon={<ExperimentOutlined />}
          loading={testLoading}
          onClick={handleTest}
          style={{ marginTop: 8 }}
        >
          试筛选
        </Button>
        {renderTestResult()}
      </div>
    </Spin>
  );
}
