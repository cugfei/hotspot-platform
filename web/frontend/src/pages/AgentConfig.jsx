import React, { useState, useEffect, useCallback } from 'react';
import { Card, Input, Button, message, Spin, Space, Tooltip, Typography, Tag, Divider } from 'antd';
import {
  RobotOutlined,
  InfoCircleOutlined,
  CheckCircleOutlined,
  PlusOutlined,
  DeleteOutlined,
  WarningOutlined,
} from '@ant-design/icons';
import { getConfigModule, updateConfigModule } from '../services/config';

const { TextArea } = Input;
const { Text } = Typography;

// ==================== 智能体（广电采编助手）字段定义 ====================

const AGENT_FIELDS = [
  { key: 'name', label: '助手名称', type: 'input', description: '智能体对外展示的名称' },
  { key: 'description', label: '助手简介', type: 'textarea', description: '一句话描述助手的核心能力' },
  { key: 'role', label: '角色定位', type: 'textarea', description: '智能体在采编流程中的角色定位' },
  { key: 'system_prompt', label: '系统提示词', type: 'textarea', description: '设定助手人格与行为边界的核心提示词' },
  { key: 'writing_guide', label: '写稿引导', type: 'textarea', description: '写稿辅助时使用的专业引导（选题角度 / 内容框架 / 切入方式 / 参考信源）' },
];

export default function AgentConfig() {
  const [config, setConfig] = useState({});
  const [loading, setLoading] = useState(false);
  const [saving, setSaving] = useState(false);
  const [lastSavedTime, setLastSavedTime] = useState(null);

  // 加载智能体配置（agent 模块）
  const loadConfig = useCallback(async () => {
    setLoading(true);
    try {
      const res = await getConfigModule('agent');
      if (res?.success) {
        setConfig(res.data.value || {});
      }
    } catch (e) {
      message.error('加载智能体配置失败');
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    loadConfig();
  }, [loadConfig]);

  // 保存整个 agent 模块
  const saveConfig = async (value) => {
    setSaving(true);
    try {
      const res = await updateConfigModule('agent', value);
      if (res?.success) {
        message.success('智能体配置已保存');
        setLastSavedTime(new Date().toLocaleTimeString());
      }
    } catch (e) {
      message.error('保存失败');
    } finally {
      setSaving(false);
    }
  };

  const handleFieldChange = (key, val) => {
    const next = { ...config, [key]: val };
    setConfig(next);
    saveConfig(next);
  };

  // example_questions 动态列表（写稿辅助快捷卡片数据）
  const exampleQuestions = Array.isArray(config.example_questions) ? config.example_questions : [];

  const handleQuestionChange = (idx, val) => {
    const next = [...exampleQuestions];
    next[idx] = val;
    const cfg = { ...config, example_questions: next };
    setConfig(cfg);
    saveConfig(cfg);
  };

  const handleAddQuestion = () => {
    const next = [...exampleQuestions, ''];
    const cfg = { ...config, example_questions: next };
    setConfig(cfg);
    saveConfig(cfg);
  };

  const handleRemoveQuestion = (idx) => {
    const next = exampleQuestions.filter((_, i) => i !== idx);
    const cfg = { ...config, example_questions: next };
    setConfig(cfg);
    saveConfig(cfg);
  };

  const renderControl = (field) => {
    const val = config[field.key] ?? '';
    if (field.type === 'textarea') {
      return (
        <TextArea
          value={val}
          onChange={(e) => handleFieldChange(field.key, e.target.value)}
          autoSize={{ minRows: field.key === 'system_prompt' ? 8 : 3, maxRows: 30 }}
          style={{ maxWidth: 720 }}
        />
      );
    }
    return (
      <Input
        value={val}
        onChange={(e) => handleFieldChange(field.key, e.target.value)}
        style={{ maxWidth: 480 }}
      />
    );
  };

  return (
    <div style={{ padding: 24 }}>
      <Card
        title={
          <Space>
            <RobotOutlined />
            <span>智能体配置（广电采编助手）</span>
            {lastSavedTime && (
              <Tag icon={<CheckCircleOutlined />} color="success" style={{ marginLeft: 8 }}>
                已同步 {lastSavedTime}
              </Tag>
            )}
          </Space>
        }
        bordered={false}
      >
        <div
          style={{
            background: '#fff7e6',
            border: '1px solid #ffd591',
            borderRadius: 6,
            padding: '8px 12px',
            marginBottom: 16,
            color: '#ad6800',
          }}
        >
          <WarningOutlined style={{ marginRight: 6 }} />
          该页面仅管理员可访问。此处修改将影响「智能助手」的人格、欢迎语与写稿辅助行为。
        </div>

        <Spin spinning={loading}>
          <div style={{ maxWidth: 760 }}>
            {AGENT_FIELDS.map((field) => (
              <div key={field.key} style={{ marginBottom: 20 }}>
                <div style={{ fontWeight: 600, marginBottom: 6 }}>
                  <Space size={4}>
                    <span>{field.label}</span>
                    <Tooltip title={field.description}>
                      <InfoCircleOutlined style={{ color: '#999', fontSize: 12 }} />
                    </Tooltip>
                  </Space>
                </div>
                {renderControl(field)}
              </div>
            ))}

            <Divider />

            <div style={{ fontWeight: 600, marginBottom: 6 }}>示例问题（写稿辅助快捷卡片）</div>
            <div style={{ color: '#888', fontSize: 12, marginBottom: 10 }}>
              这些会展示在普通用户的「智能助手」空状态快捷入口中。
            </div>
            {exampleQuestions.map((q, idx) => (
              <div
                key={idx}
                style={{ display: 'flex', gap: 8, marginBottom: 8, alignItems: 'center' }}
              >
                <Input
                  value={q}
                  onChange={(e) => handleQuestionChange(idx, e.target.value)}
                  placeholder={`示例问题 ${idx + 1}`}
                  style={{ maxWidth: 640 }}
                />
                <Button
                  icon={<DeleteOutlined />}
                  danger
                  onClick={() => handleRemoveQuestion(idx)}
                />
              </div>
            ))}
            <Button
              icon={<PlusOutlined />}
              onClick={handleAddQuestion}
              style={{ marginTop: 4 }}
            >
              添加示例问题
            </Button>
          </div>
        </Spin>
      </Card>
    </div>
  );
}
