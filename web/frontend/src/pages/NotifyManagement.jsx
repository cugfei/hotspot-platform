// src/pages/NotifyManagement.jsx
// 合并原「通知配置」(订阅管理) 与「通知存储」(渠道配置 + 存储配置) 为统一通知管理页。
import React, { useState, useEffect, useCallback } from 'react';
import {
  Card,
  Row,
  Col,
  Statistic,
  Button,
  Switch,
  Tag,
  Space,
  Modal,
  message,
  Spin,
  Empty,
  Typography,
  Tooltip,
  Badge,
  List,
  Avatar,
  Tabs,
  Input,
  InputNumber,
  Select,
  Form,
  Divider,
} from 'antd';
import {
  PlusOutlined,
  BellOutlined,
  SendOutlined,
  PlayCircleOutlined,
  EditOutlined,
  DeleteOutlined,
  ExclamationCircleOutlined,
  CheckCircleOutlined,
  ReloadOutlined,
  GlobalOutlined,
  ApiOutlined,
  MailOutlined,
  DingtalkOutlined,
  WechatOutlined,
  SlackOutlined,
  FileTextOutlined,
  DatabaseOutlined,
  InfoCircleOutlined,
} from '@ant-design/icons';
import CreateSubscriptionModal from '../components/notifications/CreateSubscriptionModal';
import NotificationLogPanel from '../components/notifications/NotificationLogPanel';
import notificationsApi from '../services/notifications';
import { getConfig, updateConfigModule } from '../services/config';

const { Text, Title, Paragraph } = Typography;
const { TextArea } = Input;

// ==================== 订阅类型配置（原 Notifications） ====================
const SUBSCRIPTION_TYPES = {
  rss: {
    icon: <GlobalOutlined />,
    label: 'RSS',
    color: 'orange',
  },
  webhook: {
    icon: <ApiOutlined />,
    label: 'Webhook',
    color: 'blue',
  },
  email: {
    icon: <MailOutlined />,
    label: '邮件',
    color: 'green',
  },
  dingtalk: {
    icon: <DingtalkOutlined />,
    label: '钉钉',
    color: '#0089ff',
  },
  wechat_work: {
    icon: <WechatOutlined />,
    label: '企微',
    color: '#07c160',
  },
  slack: {
    icon: <SlackOutlined />,
    label: 'Slack',
    color: '#4a154b',
  },
};

// ==================== 渠道元数据定义（原 NotifyStorage） ====================
const CHANNEL_META = {
  feishu: {
    label: '飞书',
    fields: [{ key: 'webhook_url', label: 'Webhook URL', type: 'input', placeholder: '飞书机器人 Webhook 地址' }],
  },
  dingtalk: {
    label: '钉钉',
    fields: [{ key: 'webhook_url', label: 'Webhook URL', type: 'input', placeholder: '钉钉机器人 Webhook 地址' }],
  },
  wework: {
    label: '企业微信',
    fields: [
      { key: 'webhook_url', label: 'Webhook URL', type: 'input', placeholder: '企业微信机器人 Webhook 地址' },
      {
        key: 'msg_type',
        label: '消息类型',
        type: 'select',
        options: [
          { value: 'markdown', label: 'Markdown' },
          { value: 'text', label: '纯文本' },
        ],
      },
    ],
  },
  telegram: {
    label: 'Telegram',
    fields: [
      { key: 'bot_token', label: 'Bot Token', type: 'input', placeholder: 'Telegram Bot Token' },
      { key: 'chat_id', label: 'Chat ID', type: 'input', placeholder: '目标 Chat ID 或频道名' },
    ],
  },
  email: {
    label: '邮件',
    fields: [
      { key: 'from', label: '发件人地址', type: 'input', placeholder: 'sender@example.com' },
      { key: 'to', label: '收件人地址', type: 'input', placeholder: 'recipient@example.com' },
      { key: 'password', label: 'SMTP 密码 / 授权码', type: 'password' },
      { key: 'smtp_server', label: 'SMTP 服务器', type: 'input', placeholder: 'smtp.example.com' },
      { key: 'smtp_port', label: 'SMTP 端口', type: 'input', placeholder: '465 / 587' },
    ],
  },
  ntfy: {
    label: 'ntfy',
    fields: [
      { key: 'server_url', label: '服务器地址', type: 'input', placeholder: 'https://ntfy.sh' },
      { key: 'topic', label: 'Topic', type: 'input', placeholder: '通知主题名称' },
      { key: 'token', label: 'Token（可选）', type: 'input', placeholder: '访问令牌，留空为公开' },
    ],
  },
  bark: {
    label: 'Bark',
    fields: [{ key: 'url', label: 'Bark URL', type: 'input', placeholder: 'https://api.day.app/YOUR_KEY' }],
  },
  slack: {
    label: 'Slack',
    fields: [{ key: 'webhook_url', label: 'Webhook URL', type: 'input', placeholder: 'Slack Incoming Webhook URL' }],
  },
  generic_webhook: {
    label: '通用Webhook',
    fields: [
      { key: 'webhook_url', label: 'Webhook URL', type: 'input', placeholder: '目标 Webhook 地址' },
      { key: 'payload_template', label: 'Payload 模板', type: 'textarea', placeholder: '自定义 JSON 模板，支持 {{变量}} 占位符', rows: 3 },
    ],
  },
};

// 判断渠道是否已配置（以 webhook_url 或 url 为主要依据）
function isChannelConfigured(channelKey, channelData) {
  if (channelKey === 'telegram') return !!(channelData?.bot_token && channelData?.chat_id);
  if (channelKey === 'email') return !!channelData?.from;
  if (channelKey === 'ntfy') return !!(channelData?.server_url && channelData?.topic);
  if (channelKey === 'generic_webhook') return !!channelData?.webhook_url;
  // feishu, dingtalk, wework, bark, slack — 以 webhook_url/url 判断
  const urlField = channelKey === 'bark' ? 'url' : 'webhook_url';
  return !!channelData?.[urlField];
}

export default function NotifyManagement() {
  // ==================== 订阅管理相关 state ====================
  const [subLoading, setSubLoading] = useState(false);
  const [subscriptions, setSubscriptions] = useState([]);
  const [stats, setStats] = useState(null);
  const [modalVisible, setModalVisible] = useState(false);
  const [editingSubscription, setEditingSubscription] = useState(null);
  const [logPanelVisible, setLogPanelVisible] = useState(false);
  const [selectedSubscriptionId, setSelectedSubscriptionId] = useState(null);

  // ==================== 配置相关 state（渠道凭证 / 存储） ====================
  const [config, setConfig] = useState({});
  const [configLoading, setConfigLoading] = useState(false);
  const [saving, setSaving] = useState({});
  const [lastSavedTime, setLastSavedTime] = useState(null);

  // ==================== 加载数据 ====================
  const loadSubscriptions = useCallback(async () => {
    setSubLoading(true);
    try {
      const [subsResult, statsResult] = await Promise.all([
        notificationsApi.getSubscriptions({ limit: 100 }),
        notificationsApi.getNotificationStats(),
      ]);

      if (subsResult?.data) {
        setSubscriptions(subsResult.data);
      }
      if (statsResult?.data) {
        setStats(statsResult.data);
      }
    } catch (error) {
      message.error('加载订阅数据失败');
      console.error(error);
    } finally {
      setSubLoading(false);
    }
  }, []);

  const loadConfig = useCallback(async () => {
    setConfigLoading(true);
    try {
      const res = await getConfig();
      if (res?.success) {
        setConfig(res.data.parsed || {});
      }
    } catch (e) {
      message.error('加载配置失败');
    } finally {
      setConfigLoading(false);
    }
  }, []);

  useEffect(() => {
    loadSubscriptions();
    loadConfig();
  }, [loadSubscriptions, loadConfig]);

  // ==================== 订阅管理操作 ====================
  const handleCreate = () => {
    setEditingSubscription(null);
    setModalVisible(true);
  };

  const handleEdit = (subscription) => {
    setEditingSubscription(subscription);
    setModalVisible(true);
  };

  const handleDelete = (subscription) => {
    Modal.confirm({
      title: '确认删除',
      icon: <ExclamationCircleOutlined />,
      content: `确定要删除订阅 "${subscription.name}" 吗？此操作不可恢复。`,
      okText: '删除',
      okType: 'danger',
      cancelText: '取消',
      onOk: async () => {
        try {
          await notificationsApi.deleteSubscription(subscription.id);
          message.success('删除成功');
          loadSubscriptions();
        } catch (error) {
          message.error('删除失败');
        }
      },
    });
  };

  const handleToggleActive = async (subscription) => {
    try {
      await notificationsApi.updateSubscription(subscription.id, {
        is_active: !subscription.is_active,
      });
      message.success(`${subscription.is_active ? '已禁用' : '已启用'}`);
      loadSubscriptions();
    } catch (error) {
      message.error('操作失败');
    }
  };

  const handleTrigger = async (subscription) => {
    try {
      message.loading({ content: '正在发送通知...', key: `trigger-${subscription.id}` });
      const result = await notificationsApi.triggerSubscription(subscription.id);

      if (result?.success) {
        message.success({ content: '通知发送成功', key: `trigger-${subscription.id}` });
        loadSubscriptions();
      } else {
        message.error({ content: result?.message || '发送失败', key: `trigger-${subscription.id}` });
      }
    } catch (error) {
      message.error({ content: '触发失败', key: `trigger-${subscription.id}` });
    }
  };

  const handleTest = async (subscription) => {
    try {
      message.loading({ content: '正在测试发送...', key: `test-${subscription.id}` });
      const result = await notificationsApi.testSubscription(subscription.id);

      if (result?.success) {
        message.success({
          content: `测试成功！耗时 ${result.duration_seconds}s`,
          key: `test-${subscription.id}`,
        });
      } else {
        message.error({
          content: result?.error || '测试失败',
          key: `test-${subscription.id}`,
        });
      }
    } catch (error) {
      message.error({ content: '测试失败', key: `test-${subscription.id}` });
    }
  };

  const handleViewLogs = (subscriptionId) => {
    setSelectedSubscriptionId(subscriptionId);
    setLogPanelVisible(true);
  };

  const handleModalSuccess = () => {
    setModalVisible(false);
    setEditingSubscription(null);
    loadSubscriptions();
  };

  // 格式化时间
  const formatTime = (timeStr) => {
    if (!timeStr) return '-';
    const date = new Date(timeStr);
    return date.toLocaleString('zh-CN', {
      month: '2-digit',
      day: '2-digit',
      hour: '2-digit',
      minute: '2-digit',
    });
  };

  // 脱敏显示URL
  const maskUrl = (url) => {
    if (!url) return '-';
    try {
      const urlObj = new URL(url);
      return `${urlObj.protocol}//${urlObj.hostname}${urlObj.pathname ? '/...' : ''}`;
    } catch {
      return url.length > 40 ? url.substring(0, 40) + '...' : url;
    }
  };

  // ==================== Notification 模块操作（渠道凭证） ====================

  /** 更新 notification 顶层字段（如 enabled） */
  const handleNotifTopChange = (field, value) => {
    const notif = JSON.parse(JSON.stringify(config.notification || {}));
    notif[field] = value;
    setConfig((prev) => ({ ...prev, notification: notif }));
    saveModule('notification', notif);
  };

  /** 更新某个渠道的某个字段 */
  const handleChannelFieldChange = (channelKey, fieldKey, value) => {
    const notif = JSON.parse(JSON.stringify(config.notification || {}));
    if (!notif.channels) notif.channels = {};
    if (!notif.channels[channelKey]) notif.channels[channelKey] = {};
    notif.channels[channelKey][fieldKey] = value;
    setConfig((prev) => ({ ...prev, notification: notif }));
    saveModule('notification', notif);
  };

  /** 渲染单个渠道卡片内的字段 */
  const renderChannelField = (channelKey, field, channelData) => {
    const val = channelData?.[field.key] ?? '';

    switch (field.type) {
      case 'select':
        return (
          <Select
            value={val || undefined}
            onChange={(v) => handleChannelFieldChange(channelKey, field.key, v)}
            options={field.options || []}
            style={{ width: '100%' }}
            placeholder={`请选择${field.label}`}
          />
        );
      case 'password':
        return (
          <Input.Password
            value={val || ''}
            onChange={(e) => handleChannelFieldChange(channelKey, field.key, e.target.value)}
            placeholder={field.placeholder || ''}
          />
        );
      case 'textarea':
        return (
          <TextArea
            value={val || ''}
            onChange={(e) => handleChannelFieldChange(channelKey, field.key, e.target.value)}
            rows={field.rows || 3}
            placeholder={field.placeholder || ''}
          />
        );
      case 'number':
        return (
          <InputNumber
            value={val}
            onChange={(v) => handleChannelFieldChange(channelKey, field.key, v)}
            style={{ width: '100%' }}
            min={field.min}
            max={field.max}
          />
        );
      default:
        return (
          <Input
            value={val || ''}
            onChange={(e) => handleChannelFieldChange(channelKey, field.key, e.target.value)}
            placeholder={field.placeholder || ''}
          />
        );
    }
  };

  /** 渲染 渠道配置 Tab 内容 */
  const renderChannelConfig = () => {
    const notif = config.notification || {};
    const channels = notif.channels || {};
    const channelKeys = Object.keys(CHANNEL_META);

    return (
      <div>
        {/* 总开关 */}
        <Card size="small" style={{ marginBottom: 16, background: '#fafafa' }}>
          <Space>
            <Text strong>推送通知总开关</Text>
            <Switch
              checked={notif.enabled !== false}
              onChange={(v) => handleNotifTopChange('enabled', v)}
              loading={saving.notification}
            />
            <Tag color={notif.enabled !== false ? 'green' : 'default'}>
              {notif.enabled !== false ? '已启用' : '已禁用'}
            </Tag>
          </Space>
        </Card>

        <Divider orientation="left">通知渠道</Divider>

        {/* 渠道卡片列表 */}
        <div
          style={{
            display: 'grid',
            gridTemplateColumns: 'repeat(auto-fill, minmax(420px, 1fr))',
            gap: 12,
          }}
        >
          {channelKeys.map((key) => {
            const meta = CHANNEL_META[key];
            const chData = channels[key] || {};
            const configured = isChannelConfigured(key, chData);

            return (
              <Card
                key={key}
                size="small"
                title={<Text strong>{meta.label}</Text>}
                extra={
                  <Tag color={configured ? 'green' : 'default'}>
                    {configured ? '已配置' : '未配置'}
                  </Tag>
                }
              >
                <Form layout="vertical" size="small">
                  {meta.fields.map((f) => (
                    <Form.Item key={f.key} label={f.label} style={{ marginBottom: 10 }}>
                      {renderChannelField(key, f, chData)}
                    </Form.Item>
                  ))}
                </Form>
              </Card>
            );
          })}
        </div>
      </div>
    );
  };

  // ==================== Storage 模块操作 ====================

  /** 保存指定模块 */
  const saveModule = async (moduleKey, value) => {
    setSaving((prev) => ({ ...prev, [moduleKey]: true }));
    try {
      const res = await updateConfigModule(moduleKey, value);
      if (res?.success) {
        message.success(`[${moduleKey}] 已保存`);
        setConfig((prev) => ({ ...prev, [moduleKey]: value }));
        setLastSavedTime(new Date().toLocaleTimeString());
      } else {
        message.error(res?.message || '保存失败');
      }
    } catch (e) {
      message.error('保存失败');
    } finally {
      setSaving((prev) => {
        const next = { ...prev };
        delete next[moduleKey];
        return next;
      });
    }
  };

  /** 更新 storage 字段（支持点分路径如 local.data_dir） */
  const handleStorageChange = (fieldPath, value) => {
    const storage = JSON.parse(JSON.stringify(config.storage || {}));
    if (fieldPath.includes('.')) {
      const parts = fieldPath.split('.');
      let obj = storage;
      for (let i = 0; i < parts.length - 1; i++) {
        if (!obj[parts[i]]) obj[parts[i]] = {};
        obj = obj[parts[i]];
      }
      obj[parts[parts.length - 1]] = value;
    } else {
      storage[fieldPath] = value;
    }
    setConfig((prev) => ({ ...prev, storage }));
    saveModule('storage', storage);
  };

  /** 获取 storage 嵌套字段的值 */
  const getStorageValue = (fieldPath) => {
    try {
      let v = config.storage;
      for (const p of fieldPath.split('.')) {
        if (v && typeof v === 'object') v = v[p];
        else return undefined;
      }
      return v;
    } catch {
      return undefined;
    }
  };

  /** 渲染 存储配置 Tab 内容 */
  const renderStorageConfig = () => {
    const storage = config.storage || {};

    return (
      <div>
        <Form layout="vertical" style={{ maxWidth: 640 }}>
          {/* 存储后端 */}
          <Form.Item label="存储后端">
            <Select
              value={storage.backend || 'auto'}
              onChange={(v) => handleStorageChange('backend', v)}
              options={[
                { value: 'auto', label: 'auto（自动选择）' },
                { value: 'local', label: 'local（本地存储）' },
                { value: 'remote', label: 'remote（远程存储）' },
              ]}
            />
          </Form.Item>

          {/* 输出格式 */}
          <Divider orientation="left">输出格式</Divider>

          <Space direction="vertical" size="middle" style={{ width: '100%', maxWidth: 400 }}>
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
              <Space>
                <Text>SQLite 数据库</Text>
                <InfoCircleOutlined style={{ color: '#999', fontSize: 13 }} />
              </Space>
              <Switch
                size="small"
                checked={storage.formats?.sqlite !== false}
                onChange={(v) => {
                  const s = { ...storage };
                  if (!s.formats) s.formats = {};
                  s.formats.sqlite = v;
                  setConfig((prev) => ({ ...prev, storage: s }));
                  saveModule('storage', s);
                }}
                loading={saving.storage}
              />
            </div>

            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
              <Space>
                <Text>TXT 文本</Text>
              </Space>
              <Switch
                size="small"
                checked={storage.formats?.txt === true}
                onChange={(v) => {
                  const s = { ...storage };
                  if (!s.formats) s.formats = {};
                  s.formats.txt = v;
                  setConfig((prev) => ({ ...prev, storage: s }));
                  saveModule('storage', s);
                }}
                loading={saving.storage}
              />
            </div>

            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
              <Space>
                <Text>HTML 报告</Text>
              </Space>
              <Switch
                size="small"
                checked={storage.formats?.html !== false}
                onChange={(v) => {
                  const s = { ...storage };
                  if (!s.formats) s.formats = {};
                  s.formats.html = v;
                  setConfig((prev) => ({ ...prev, storage: s }));
                  saveModule('storage', s);
                }}
                loading={saving.storage}
              />
            </div>
          </Space>

          {/* 本地存储 */}
          <Divider orientation="left">本地存储</Divider>

          <Form.Item label="数据目录 (data_dir)">
            <Input
              value={getStorageValue('local.data_dir') || 'output'}
              onChange={(e) => handleStorageChange('local.data_dir', e.target.value)}
              placeholder="输出目录路径，默认 output"
            />
          </Form.Item>

          <Form.Item
            label={
              <Space>
                <span>保留天数</span>
                <Text type="secondary" style={{ fontWeight: 'normal', fontSize: 12 }}>0 = 永不删除</Text>
              </Space>
            }
          >
            <InputNumber
              value={getStorageValue('local.retention_days') ?? 0}
              min={0}
              max={365}
              onChange={(v) => handleStorageChange('local.retention_days', v)}
              style={{ width: 120 }}
            />
          </Form.Item>

          {/* 远程存储 */}
          <Divider orientation="left">远程存储</Divider>

          <Form.Item label="保留天数">
            <InputNumber
              value={getStorageValue('remote.retention_days') ?? 0}
              min={0}
              max={365}
              onChange={(v) => handleStorageChange('remote.retention_days', v)}
              style={{ width: 120 }}
            />
          </Form.Item>

          <Form.Item label="Endpoint URL">
            <Input
              value={getStorageValue('remote.endpoint_url') || ''}
              onChange={(e) => handleStorageChange('remote.endpoint_url', e.target.value)}
              placeholder="S3 兼容端点地址"
            />
          </Form.Item>

          <Form.Item label="Bucket 名称">
            <Input
              value={getStorageValue('remote.bucket_name') || ''}
              onChange={(e) => handleStorageChange('remote.bucket_name', e.target.value)}
              placeholder="存储桶名称"
            />
          </Form.Item>

          <Form.Item label="Access Key ID">
            <Input.Password
              value={getStorageValue('remote.access_key_id') || ''}
              onChange={(e) => handleStorageChange('remote.access_key_id', e.target.value)}
              placeholder="访问密钥 ID"
            />
          </Form.Item>

          <Form.Item label="Secret Access Key">
            <Input.Password
              value={getStorageValue('remote.secret_access_key') || ''}
              onChange={(e) => handleStorageChange('remote.secret_access_key', e.target.value)}
              placeholder="秘密访问密钥"
            />
          </Form.Item>

          <Form.Item label="Region">
            <Input
              value={getStorageValue('remote.region') || ''}
              onChange={(e) => handleStorageChange('remote.region', e.target.value)}
              placeholder="如 us-east-1"
            />
          </Form.Item>

          {/* 远程拉取 */}
          <Divider orientation="left">远程拉取</Divider>

          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 12 }}>
            <Space>
              <Text strong>启用远程拉取</Text>
            </Space>
            <Switch
              size="small"
              checked={storage.pull?.enabled === true}
              onChange={(v) => {
                const s = { ...storage };
                if (!s.pull) s.pull = {};
                s.pull.enabled = v;
                setConfig((prev) => ({ ...prev, storage: s }));
                saveModule('storage', s);
              }}
              loading={saving.storage}
            />
          </div>

          <Form.Item label="拉取天数范围">
            <Space>
              <InputNumber
                value={storage.pull?.days ?? 7}
                min={1}
                max={90}
                onChange={(v) => {
                  const s = { ...storage };
                  if (!s.pull) s.pull = {};
                  s.pull.days = v;
                  setConfig((prev) => ({ ...prev, storage: s }));
                  saveModule('storage', s);
                }}
                style={{ width: 100 }}
              />
              <Text type="secondary" style={{ fontSize: 12 }}>1 ~ 90 天</Text>
            </Space>
          </Form.Item>
        </Form>
      </div>
    );
  };

  // ==================== 订阅管理 Tab 内容 ====================
  const renderSubscriptionManagement = () => (
    <div className="notifications-page">
      {/* 统计卡片 */}
      <Row gutter={[16, 16]} style={{ marginBottom: 24 }}>
        <Col xs={12} sm={6}>
          <Card>
            <Statistic
              title="总订阅数"
              value={stats?.total_subscriptions || 0}
              prefix={<BellOutlined />}
            />
          </Card>
        </Col>
        <Col xs={12} sm={6}>
          <Card>
            <Statistic
              title="活跃订阅"
              value={stats?.active_subscriptions || 0}
              valueStyle={{ color: '#52c41a' }}
              prefix={<CheckCircleOutlined />}
            />
          </Card>
        </Col>
        <Col xs={12} sm={6}>
          <Card>
            <Statistic
              title="今日触发次数"
              value={stats?.today_triggers || 0}
              prefix={<SendOutlined />}
            />
          </Card>
        </Col>
        <Col xs={12} sm={6}>
          <Card>
            <Statistic
              title="成功率"
              value={stats?.success_rate || 0}
              suffix="%"
              precision={1}
              valueStyle={{
                color: (stats?.success_rate || 0) >= 90 ? '#52c41a' : '#faad14',
              }}
            />
          </Card>
        </Col>
      </Row>

      {/* 操作栏 */}
      <Card style={{ marginBottom: 16 }}>
        <Row justify="space-between" align="middle">
          <Col>
            <Title level={4} style={{ margin: 0 }}>
              通知订阅列表
            </Title>
          </Col>
          <Col>
            <Space>
              <Button icon={<ReloadOutlined />} onClick={loadSubscriptions}>
                刷新
              </Button>
              <Button type="primary" icon={<PlusOutlined />} onClick={handleCreate}>
                创建订阅
              </Button>
            </Space>
          </Col>
        </Row>
      </Card>

      {/* 订阅列表 */}
      <Spin spinning={subLoading}>
        {subscriptions.length === 0 && !subLoading ? (
          <Empty
            description="暂无订阅配置"
            image={Empty.PRESENTED_IMAGE_SIMPLE}
          >
            <Button type="primary" icon={<PlusOutlined />} onClick={handleCreate}>
              创建第一个订阅
            </Button>
          </Empty>
        ) : (
          <List
            grid={{ gutter: 16, xs: 1, sm: 1, md: 2, lg: 2, xl: 3 }}
            dataSource={subscriptions}
            renderItem={(item) => {
              const typeConfig = SUBSCRIPTION_TYPES[item.subscription_type] || SUBSCRIPTION_TYPES.webhook;

              return (
                <List.Item>
                  <Card
                    hoverable
                    actions={[
                      <Tooltip title="编辑">
                        <Button
                          type="text"
                          icon={<EditOutlined />}
                          onClick={() => handleEdit(item)}
                        />
                      </Tooltip>,
                      <Tooltip title="测试">
                        <Button
                          type="text"
                          icon={<SendOutlined />}
                          onClick={() => handleTest(item)}
                        />
                      </Tooltip>,
                      <Tooltip title="手动触发">
                        <Button
                          type="text"
                          icon={<PlayCircleOutlined />}
                          onClick={() => handleTrigger(item)}
                        />
                      </Tooltip>,
                      <Tooltip title="查看日志">
                        <Button
                          type="text"
                          icon={<FileTextOutlined />}
                          onClick={() => handleViewLogs(item.id)}
                        />
                      </Tooltip>,
                      <Tooltip title="删除">
                        <Button
                          type="text"
                          danger
                          icon={<DeleteOutlined />}
                          onClick={() => handleDelete(item)}
                        />
                      </Tooltip>,
                    ]}
                  >
                    <Card.Meta
                      avatar={
                        <Avatar
                          style={{
                            backgroundColor: typeConfig.color,
                            fontSize: 20,
                          }}
                          icon={typeConfig.icon}
                        />
                      }
                      title={
                        <Space>
                          <Text strong>{item.name}</Text>
                          <Tag color={typeConfig.color}>{typeConfig.label}</Tag>
                          {!item.is_active && <Tag color="default">已禁用</Tag>}
                        </Space>
                      }
                      description={
                        <div style={{ marginTop: 8 }}>
                          <div style={{ marginBottom: 4 }}>
                            <Text type="secondary" style={{ fontSize: 12 }}>
                              目标地址:
                            </Text>
                            <br />
                            <Text code style={{ fontSize: 11 }}>
                              {maskUrl(item.target_url)}
                            </Text>
                          </div>

                          <Row gutter={8} style={{ marginTop: 8, fontSize: 12 }}>
                            <Col span={12}>
                              <Text type="secondary">最后触发:</Text>
                              <br />
                              <Text>{formatTime(item.last_triggered_at)}</Text>
                            </Col>
                            <Col span={12}>
                              <Text type="secondary">成功率:</Text>
                              <br />
                              <Text style={{ color: item.success_rate >= 80 ? '#52c41a' : '#faad14' }}>
                                {item.success_rate}%
                              </Text>
                              <span style={{ marginLeft: 8, color: '#999' }}>
                                ({item.success_count}/{item.total_triggers})
                              </span>
                            </Col>
                          </Row>

                          <div style={{ marginTop: 8 }}>
                            <Switch
                              size="small"
                              checked={item.is_active}
                              onChange={() => handleToggleActive(item)}
                              checkedChildren="启用"
                              unCheckedChildren="禁用"
                            />
                            <Text type="secondary" style={{ marginLeft: 8 }}>
                              {item.trigger_mode === 'scheduled'
                                ? item.schedule_cron || '定时任务'
                                : item.trigger_mode === 'event'
                                  ? '事件触发'
                                  : '手动触发'}
                            </Text>
                          </div>
                        </div>
                      }
                    />
                  </Card>
                </List.Item>
              );
            }}
          />
        )}
      </Spin>
    </div>
  );

  // ==================== 主渲染 ====================
  const tabItems = [
    {
      key: 'subscriptions',
      label: (
        <span>
          <BellOutlined /> 订阅管理
        </span>
      ),
      children: renderSubscriptionManagement(),
    },
    {
      key: 'channel',
      label: (
        <span>
          <ApiOutlined /> 渠道配置
        </span>
      ),
      children: renderChannelConfig(),
    },
    {
      key: 'storage',
      label: (
        <span>
          <DatabaseOutlined /> 存储配置
        </span>
      ),
      children: renderStorageConfig(),
    },
  ];

  return (
    <div style={{ padding: 24 }}>
      <Card
        title={
          <Space>
            <BellOutlined />
            <span>通知管理</span>
            {lastSavedTime && (
              <Tag icon={<CheckCircleOutlined />} color="success" style={{ marginLeft: 8 }}>
                已同步 {lastSavedTime}
              </Tag>
            )}
          </Space>
        }
        bordered={false}
      >
        <Spin spinning={configLoading || subLoading}>
          <Tabs items={tabItems} type="card" size="middle" />
        </Spin>
      </Card>

      {/* 创建/编辑弹窗 */}
      <CreateSubscriptionModal
        visible={modalVisible}
        subscription={editingSubscription}
        onSuccess={handleModalSuccess}
        onCancel={() => {
          setModalVisible(false);
          setEditingSubscription(null);
        }}
      />

      {/* 日志面板 */}
      <NotificationLogPanel
        visible={logPanelVisible}
        subscriptionId={selectedSubscriptionId}
        onClose={() => {
          setLogPanelVisible(false);
          setSelectedSubscriptionId(null);
        }}
      />
    </div>
  );
}
