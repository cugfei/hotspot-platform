import { useState, useEffect, useCallback, useRef } from 'react';
import { useNavigate } from 'react-router-dom';
import { Card, Tabs, Form, Input, Button, Avatar, Tag, Descriptions, Table, message, Spin, Divider, Typography, Statistic, Radio, Switch, Select, Popconfirm, Row, Col, Space } from 'antd';
import {
  UserOutlined,
  SafetyCertificateOutlined,
  HistoryOutlined,
  SafetyCertificateOutlined as ShieldIcon,
  EditOutlined,
  LockOutlined,
  MailOutlined,
  CheckCircleOutlined,
  UploadOutlined,
  LogoutOutlined,
  GlobalOutlined,
  DesktopOutlined,
  CalendarOutlined,
  LoginOutlined,
  ReloadOutlined,
  DeleteOutlined,
} from '@ant-design/icons';
import { useAuth } from '../contexts/AuthContext';
import { usePreferences } from '../contexts/PreferencesContext';

const { Text, Title } = Typography;

/**
 * 个人中心页面
 *
 * Tab 1: 基本信息（昵称/邮箱/头像）
 * Tab 2: 安全设置（修改密码/登录历史/退出其他设备）
 * Tab 3: 权限信息（角色/权限列表）
 * Tab 4: 个性化设置（主题/视图/布局/复制/动画）
 * Tab 5: 我的数据/活动（统计概览）
 */
export default function ProfilePage() {
  const navigate = useNavigate();
  const { user, refreshUser, isAdmin, logout } = useAuth();
  const prefs = usePreferences();
  const [activeTab, setActiveTab] = useState('basic');
  const [profile, setProfile] = useState(null);
  const [loginHistory, setLoginHistory] = useState([]);
  const [permissions, setPermissions] = useState([]);
  const [loading, setLoading] = useState(false);
  const [avatarUploading, setAvatarUploading] = useState(false);
  const [stats, setStats] = useState(null);
  const [statsLoading, setStatsLoading] = useState(false);
  const avatarInputRef = useRef(null);
  const [avatarHistory, setAvatarHistory] = useState([]);
  const [historyLoading, setHistoryLoading] = useState(false);

  // ---- 加载个人数据 ----
  // 后端以 token 中的 current_user 识别用户，不依赖前端 username。
  // 仅以“已登录（存在 user/token）”为触发条件，避免 user 对象缺少 username 字段时
  // （例如旧版 localStorage）导致登录历史、权限等数据不加载。
  useEffect(() => {
    if (user) {
      loadProfile();
      loadLoginHistory();
      loadPermissions();
      loadAvatarHistory();
    }
  }, [user]);

  const getHeaders = () => ({
    'X-Session-Token': localStorage.getItem('trendradar_token') || '',
    'Content-Type': 'application/json',
  });

  const loadProfile = async () => {
    try {
      const res = await fetch('/api/auth/profile', { headers: getHeaders() });
      const data = await res.json();
      if (data.code === 0) setProfile(data.data);
    } catch (e) { console.error(e); }
  };

  const loadLoginHistory = async () => {
    try {
      const res = await fetch('/api/auth/profile/login-history?limit=10', { headers: getHeaders() });
      const data = await res.json();
      if (data.code === 0) setLoginHistory(data.data?.items || []);
    } catch (e) { console.error(e); }
  };

  const loadPermissions = async () => {
    try {
      const res = await fetch('/api/auth/permissions', { headers: getHeaders() });
      const data = await res.json();
      setPermissions(data.permissions || []);
    } catch (e) { console.error(e); }
  };

  // ---- 加载头像历史 ----
  const loadAvatarHistory = async () => {
    setHistoryLoading(true);
    try {
      const res = await fetch('/api/auth/profile/avatar/history', { headers: getHeaders() });
      const data = await res.json();
      if (data.code === 0) setAvatarHistory(data.data.items || []);
    } catch (e) { console.error(e); }
    finally { setHistoryLoading(false); }
  };

  // ---- 恢复历史头像 ----
  const handleRestoreAvatar = async (id) => {
    try {
      const res = await fetch('/api/auth/profile/avatar/restore', {
        method: 'POST',
        headers: getHeaders(),
        body: JSON.stringify({ id }),
      });
      const data = await res.json();
      if (data.code === 0) {
        message.success('已恢复为历史头像');
        setProfile((p) => ({ ...(p || {}), avatar: data.data.avatar }));
        formBasic?.setFieldsValue({ avatar: data.data.avatar });
        refreshUser?.();
        loadAvatarHistory();
      } else {
        message.error(data.message || '恢复失败');
      }
    } catch (e) {
      message.error('恢复失败');
    }
  };

  // ---- 删除历史头像 ----
  const handleDeleteAvatar = async (id) => {
    try {
      const res = await fetch(`/api/auth/profile/avatar/history/${id}`, {
        method: 'DELETE',
        headers: getHeaders(),
      });
      const data = await res.json();
      if (data.code === 0) {
        message.success('已删除历史头像');
        loadAvatarHistory();
      } else {
        message.error(data.message || '删除失败');
      }
    } catch (e) {
      message.error('删除失败');
    }
  };

  const loadStats = useCallback(async () => {
    setStatsLoading(true);
    try {
      const res = await fetch('/api/auth/profile/stats', { headers: getHeaders() });
      const data = await res.json();
      if (data.code === 0) setStats(data.data);
    } catch (e) {
      console.error(e);
    } finally {
      setStatsLoading(false);
    }
  }, []);

  // 进入「我的数据」时加载统计（已登录即加载，不依赖 user.username）
  useEffect(() => {
    if (activeTab === 'data' && !stats && user) loadStats();
  }, [activeTab, stats, user, loadStats]);

  // ---- 保存基本信息 ----
  const handleSaveBasic = async (values) => {
    setLoading(true);
    try {
      const res = await fetch('/api/auth/profile', {
        method: 'PUT',
        headers: getHeaders(),
        body: JSON.stringify(values),
      });
      const data = await res.json();
      if (data.code === 0) {
        message.success(data.message);
        refreshUser?.();
        loadProfile();
      } else {
        message.error(data.message || '保存失败');
      }
    } catch (e) {
      message.error('请求失败');
    } finally {
      setLoading(false);
    }
  };

  // ---- 修改密码 ----
  const handleChangePassword = async (values) => {
    setLoading(true);
    try {
      const res = await fetch('/api/auth/profile/change-password', {
        method: 'POST',
        headers: getHeaders(),
        body: JSON.stringify(values),
      });
      const data = await res.json();
      if (data.code === 0) {
        // 后端已吊销全部会话（含当前会话）并清除 Cookie，前端同步清理本地登录态
        message.success('密码修改成功，请使用新密码重新登录');
        formPwd.resetFields();
        await logout(false);
        navigate('/login', { replace: true });
      } else {
        message.error(data.detail || data.message || '修改失败');
      }
    } catch (e) {
      message.error('请求失败');
    } finally {
      setLoading(false);
    }
  };

  // ---- 头像上传（点击/选择，手动上传）----
  const handleAvatarUpload = async (file) => {
    setAvatarUploading(true);
    try {
      const body = new FormData();
      body.append('file', file);
      const res = await fetch('/api/auth/profile/avatar', {
        method: 'POST',
        headers: { 'X-Session-Token': localStorage.getItem('trendradar_token') || '' },
        body,
      });
      const data = await res.json();
      if (data.code === 0) {
        message.success('头像已更新');
        setProfile((p) => ({ ...(p || {}), avatar: data.data.avatar }));
        // 同步表单「头像 URL」字段，避免显示旧的/空的 URL
        formBasic?.setFieldsValue({ avatar: data.data.avatar });
        refreshUser?.();
        loadAvatarHistory();
      } else {
        message.error(data.message || '上传失败');
      }
    } catch (e) {
      message.error('上传失败');
    } finally {
      setAvatarUploading(false);
    }
  };

  // 原生文件选择：每次上传后清空 input.value，允许重复选择同一文件
  const handleAvatarFileChange = (e) => {
    const file = e.target.files?.[0];
    e.target.value = '';
    if (file) handleAvatarUpload(file);
  };

  // ---- 退出其他设备 ----
  const handleLogoutAll = async () => {
    try {
      const res = await fetch('/api/auth/logout-all', {
        method: 'POST',
        headers: getHeaders(),
      });
      const data = await res.json();
      if (data.code === 0) {
        message.success(data.message);
      } else {
        message.error(data.message || '操作失败');
      }
    } catch (e) {
      message.error('请求失败');
    }
  };

  const [formBasic] = Form.useForm();
  const [formPwd] = Form.useForm();

  // ---- 登录历史列定义 ----
  const historyColumns = [
    { title: '时间', dataIndex: 'created_at', key: 'time', width: 180 },
    { title: 'IP 地址', dataIndex: 'ip_address', key: 'ip', width: 150 },
    { title: '状态', key: 'status', width: 80, render: (_, r) =>
      r.success ? <Tag color="green" icon={<CheckCircleOutlined />}>成功</Tag> : <Tag color="red">失败</Tag>
    },
    { title: '原因', dataIndex: 'failure_reason', key: 'reason', render: (v) => v || '-' },
  ];

  // ---- 渲染基本信息 Tab ----
  const renderBasicInfo = () => (
    <Card size="small">
      <Form
        form={formBasic}
        onFinish={handleSaveBasic}
        layout="vertical"
        initialValues={{
          nickname: profile?.nickname || user?.nickname,
          email: profile?.email || user?.email,
          avatar: profile?.avatar || user?.avatar,
        }}
      >
        {/* 头像区域 */}
        <div style={{ textAlign: 'center', marginBottom: 24 }}>
          <Avatar size={80} icon={<UserOutlined />} src={profile?.avatar || user?.avatar}
            style={{ backgroundColor: isAdmin ? '#cf1322' : '#1677ff' }} />
          <div style={{ marginTop: 8 }}>
            <Text strong style={{ fontSize: 16 }}>{user?.username}</Text>
            {isAdmin && <Tag color="red" style={{ marginLeft: 8 }}>超级管理员</Tag>}
          </div>
          <Text type="secondary" style={{ fontSize: 12, display: 'block', marginTop: 4 }}>
            注册于 {profile?.created_at || user?.loginTime}
          </Text>
          <Button
            icon={<UploadOutlined />}
            loading={avatarUploading}
            onClick={() => avatarInputRef.current?.click()}
            style={{ marginTop: 12 }}
          >
            点击上传头像
          </Button>
          <input
            ref={avatarInputRef}
            type="file"
            accept="image/jpeg,image/png,image/webp"
            style={{ display: 'none' }}
            onChange={handleAvatarFileChange}
          />

          {/* 历史头像：更换后自动保留，可回看/恢复/删除 */}
          <Divider orientation="left" style={{ marginTop: 24 }}>
            <Text type="secondary"><HistoryOutlined /> 历史头像</Text>
          </Divider>
          {historyLoading ? (
            <Spin size="small" />
          ) : avatarHistory.length === 0 ? (
            <Text type="secondary" style={{ fontSize: 13 }}>暂无历史头像，更换头像后会自动保留。</Text>
          ) : (
            <div style={{ display: 'flex', flexWrap: 'wrap', gap: 14 }}>
              {avatarHistory.map((h) => {
                const isCurrent = h.avatar_url === (profile?.avatar || user?.avatar);
                return (
                  <div key={h.id} style={{ textAlign: 'center' }}>
                    <Avatar
                      size={56}
                      src={h.avatar_url}
                      icon={<UserOutlined />}
                      style={{
                        backgroundColor: isAdmin ? '#cf1322' : '#1677ff',
                        cursor: isCurrent ? 'default' : 'pointer',
                        outline: isCurrent ? '2px solid #52c41a' : 'none',
                        outlineOffset: 2,
                      }}
                      onClick={() => { if (!isCurrent) handleRestoreAvatar(h.id); }}
                    />
                    <div style={{ marginTop: 4 }}>
                      {isCurrent ? (
                        <Tag color="green" style={{ fontSize: 11, margin: 0 }}>当前</Tag>
                      ) : (
                        <Space size={2}>
                          <Button size="small" type="text" icon={<ReloadOutlined />} onClick={() => handleRestoreAvatar(h.id)} title="恢复此头像" />
                          <Button size="small" type="text" danger icon={<DeleteOutlined />} onClick={() => handleDeleteAvatar(h.id)} title="删除" />
                        </Space>
                      )}
                    </div>
                  </div>
                );
              })}
            </div>
          )}
        </div>

        <Form.Item name="nickname" label="昵称">
          <Input prefix={<UserOutlined />} placeholder="设置您的昵称" />
        </Form.Item>
        <Form.Item name="email" label="邮箱">
          <Input prefix={<MailOutlined />} placeholder="your@email.com" />
        </Form.Item>
        <Form.Item name="avatar" label="头像 URL（可选，留空则使用上传头像）">
          <Input placeholder="https://..." />
        </Form.Item>

        <Form.Item>
          <Button type="primary" htmlType="submit" loading={loading} icon={<EditOutlined />}>
            保存修改
          </Button>
        </Form.Item>
      </Form>
    </Card>
  );

  // ---- 渲染安全设置 Tab ----
  const renderSecurity = () => (
    <Card size="small" title={<><SafetyCertificateOutlined /> 安全设置</>} style={{ marginBottom: 16 }}>
      <Title level={5}>修改密码</Title>
      <Text type="secondary" style={{ display: 'block', marginBottom: 16 }}>
        密码要求：8位以上，必须包含大小写字母、数字和特殊字符
      </Text>
      <Form form={formPwd} onFinish={handleChangePassword} layout="vertical">
        <Form.Item name="old_password" label="当前密码" rules={[{ required: true }]}>
          <Input.Password prefix={<LockOutlined />} placeholder="输入当前密码" />
        </Form.Item>
        <Form.Item name="new_password" label="新密码"
          rules={[
            { required: true },
            { min: 8, message: '至少 8 位' },
            { pattern: /^(?=.*[a-z])(?=.*[A-Z])(?=.*\d)(?=.*[^a-zA-Z0-9])/, message: '需包含大小写+数字+特殊字符' },
          ]}>
          <Input.Password prefix={<LockOutlined />} placeholder="输入新密码" />
        </Form.Item>
        <Form.Item name="confirm_password" label="确认新密码" dependencies={['new_password']}
          rules={[
            { required: true },
            ({ getFieldValue }) => ({
              validator(_, value) {
                if (!value || getFieldValue('new_password') === value) return Promise.resolve();
                return Promise.reject(new Error('两次密码不一致'));
              },
            }),
          ]}>
          <Input.Password prefix={<SafetyCertificateOutlined />} placeholder="再次输入新密码" />
        </Form.Item>
        <Form.Item>
          <Space>
            <Button type="primary" htmlType="submit" loading={loading} icon={<LockOutlined />}>修改密码</Button>
            <Popconfirm
              title="退出其他设备？"
              description="将注销除当前会话外的所有设备/会话"
              okText="退出其他设备"
              cancelText="取消"
              onConfirm={handleLogoutAll}
            >
              <Button icon={<LogoutOutlined />} danger>退出其他设备</Button>
            </Popconfirm>
          </Space>
        </Form.Item>
      </Form>
    </Card>
  );

  // ---- 渲染登录历史 ----
  const renderHistory = () => (
    <Card size="small" title={<><HistoryOutlined /> 最近登录记录</>}>
      <Table columns={historyColumns} dataSource={loginHistory} rowKey="id" pagination={false}
        size="small" locale={{ emptyText: '暂无登录记录' }} />
    </Card>
  );

  // ---- 渲染权限信息 Tab ----
  const renderPermissions = () => (
    <Card size="small">
      <Descriptions column={1} bordered size="small">
        <Descriptions.Item label="用户名">{user?.username}</Descriptions.Item>
        <Descriptions.Item label="角色">
          <Tag color={isAdmin ? 'red' : 'blue'}>{user?.role_name || (isAdmin ? '超级管理员' : '普通用户')}</Tag>
        </Descriptions.Item>
        <Descriptions.Item label="权限数量">{permissions.length} 项</Descriptions.Item>
      </Descriptions>

      <Divider>权限列表</Divider>

      {permissions.length > 0 ? (
        <div style={{ display: 'flex', flexWrap: 'wrap', gap: 8 }}>
          {permissions.map((p) => (
            <Tag key={p} color="processing"><ShieldIcon /> {p}</Tag>
          ))}
        </div>
      ) : (
        <Text type="secondary">暂无权限数据</Text>
      )}
    </Card>
  );

  // ---- 渲染个性化设置 Tab ----
  const renderPreferences = () => {
    const { theme, setTheme, viewMode, setViewMode, wideLayout, setWideLayout, copyFormat, setCopyFormat, animationsEnabled, toggleAnimations, resetPreferences } = prefs;
    return (
      <Card size="small" title={<><ReloadOutlined /> 个性化设置</>}>
        <Text type="secondary" style={{ display: 'block', marginBottom: 16 }}>
          以下设置会即时生效，并自动同步到你的账户（跨设备生效）。
        </Text>

        <div style={{ display: 'flex', flexDirection: 'column', gap: 20 }}>
          <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', flexWrap: 'wrap', gap: 12 }}>
            <div>
              <div style={{ fontWeight: 500 }}>主题模式</div>
              <Text type="secondary" style={{ fontSize: 12 }}>亮色 / 暗色 / 跟随系统</Text>
            </div>
            <Radio.Group value={theme} onChange={(e) => setTheme(e.target.value)} optionType="button" buttonStyle="solid">
              <Radio.Button value="light">浅色</Radio.Button>
              <Radio.Button value="dark">深色</Radio.Button>
              <Radio.Button value="system">跟随系统</Radio.Button>
            </Radio.Group>
          </div>

          <Divider style={{ margin: 0 }} />

          <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', flexWrap: 'wrap', gap: 12 }}>
            <div>
              <div style={{ fontWeight: 500 }}>视图模式</div>
              <Text type="secondary" style={{ fontSize: 12 }}>热榜/素材列表的展示方式</Text>
            </div>
            <Radio.Group value={viewMode} onChange={(e) => setViewMode(e.target.value)} optionType="button" buttonStyle="solid">
              <Radio.Button value="grouped">分组</Radio.Button>
              <Radio.Button value="card">卡片</Radio.Button>
              <Radio.Button value="list">列表</Radio.Button>
            </Radio.Group>
          </div>

          <Divider style={{ margin: 0 }} />

          <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', flexWrap: 'wrap', gap: 12 }}>
            <div>
              <div style={{ fontWeight: 500 }}>宽屏布局</div>
              <Text type="secondary" style={{ fontSize: 12 }}>在宽屏下展开内容区域</Text>
            </div>
            <Switch checked={wideLayout} onChange={setWideLayout} />
          </div>

          <Divider style={{ margin: 0 }} />

          <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', flexWrap: 'wrap', gap: 12 }}>
            <div>
              <div style={{ fontWeight: 500 }}>复制格式</div>
              <Text type="secondary" style={{ fontSize: 12 }}>点击复制时采用的文本格式</Text>
            </div>
            <Select
              value={copyFormat}
              onChange={setCopyFormat}
              style={{ width: 160 }}
              options={[
                { value: 'title', label: '仅标题' },
                { value: 'url', label: '仅链接' },
                { value: 'title-url', label: '标题 + 链接' },
                { value: 'markdown', label: 'Markdown' },
              ]}
            />
          </div>

          <Divider style={{ margin: 0 }} />

          <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', flexWrap: 'wrap', gap: 12 }}>
            <div>
              <div style={{ fontWeight: 500 }}>动画效果</div>
              <Text type="secondary" style={{ fontSize: 12 }}>页面过渡与微动效</Text>
            </div>
            <Switch checked={animationsEnabled} onChange={toggleAnimations} />
          </div>
        </div>

        <Divider />

        <Button onClick={resetPreferences}>恢复默认设置</Button>
      </Card>
    );
  };

  // ---- 渲染我的数据/活动 Tab ----
  const renderMyData = () => {
    const items = [
      { title: '账号年龄', value: stats?.account_age_days, suffix: '天', icon: <CalendarOutlined /> },
      { title: '累计登录', value: stats?.login_count, suffix: '次', icon: <LoginOutlined /> },
      { title: '活跃 IP', value: stats?.distinct_ip_count, suffix: '个', icon: <GlobalOutlined /> },
      { title: '活跃设备', value: stats?.distinct_device_count, suffix: '台', icon: <DesktopOutlined /> },
      { title: '近 30 天登录', value: stats?.recent_30_login_count, suffix: '次', icon: <HistoryOutlined /> },
    ];
    return (
      <Card size="small" title={<><HistoryOutlined /> 我的数据 / 活动</>}>
        {statsLoading && !stats ? (
          <div style={{ textAlign: 'center', padding: 32 }}><Spin /></div>
        ) : (
          <>
            <Row gutter={[16, 16]}>
              {items.map((it) => (
                <Col xs={12} sm={8} key={it.title}>
                  <div style={{ padding: 16, borderRadius: 12, background: 'rgba(22,119,255,0.04)' }}>
                    <Statistic
                      title={it.title}
                      value={it.value ?? 0}
                      suffix={it.suffix}
                      prefix={<span style={{ color: '#1677ff', marginRight: 4 }}>{it.icon}</span>}
                      valueStyle={{ fontWeight: 600 }}
                    />
                  </div>
                </Col>
              ))}
            </Row>
            <Divider />
            <Descriptions column={1} bordered size="small">
              <Descriptions.Item label="注册时间">{stats?.created_at || '-'}</Descriptions.Item>
              <Descriptions.Item label="最近登录">{stats?.last_login_at || '-'}</Descriptions.Item>
              <Descriptions.Item label="最近登录 IP">{stats?.last_login_ip || '-'}</Descriptions.Item>
            </Descriptions>
          </>
        )}
      </Card>
    );
  };

  // ---- Tab 配置 ----
  const tabItems = [
    { key: 'basic', label: (<span><UserOutlined /> 基本信息</span>), children: renderBasicInfo() },
    { key: 'security', label: (<span><SafetyCertificateOutlined /> 安全设置</span>), children: (
      <>
        {renderSecurity()}
        {renderHistory()}
      </>
    )},
    { key: 'permissions', label: (<span><ShieldIcon /> 权限信息</span>), children: renderPermissions() },
    { key: 'preferences', label: (<span><ReloadOutlined /> 个性化设置</span>), children: renderPreferences() },
    { key: 'data', label: (<span><HistoryOutlined /> 我的数据</span>), children: renderMyData() },
  ];

  return (
    <div style={{ maxWidth: 800, margin: '0 auto', padding: 24 }}>
      <Card styles={{ body: { padding: 0 } }}>
        <Tabs activeKey={activeTab} items={tabItems} onChange={setActiveTab} centered size="large" />
      </Card>
    </div>
  );
}
