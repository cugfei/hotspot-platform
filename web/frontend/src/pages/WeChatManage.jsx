import { useState, useEffect, useCallback } from 'react';
import { Alert, Button, Segmented } from 'antd';
import { Link2, LayoutGrid, List } from 'lucide-react';
import PageHeader from '../components/common/PageHeader';
import MpManagePanel from '../components/wechat/MpManagePanel';
import { getWechatMps, getWechatStatus } from '../services/wechat';

// we-mp-rss 为独立平台，运行在 8001 端口，不经由热点平台反代。
// 跳转地址固定为本机局域网 IP + 8001，局域网内任意电脑可直接访问独立 WeRSS。
const getWempUrl = () => 'http://192.168.12.71:8001/';

/**
 * 公众号管理独立页面：从 /wechat 的「公众号管理」Tab 拆出。
 * 统一展示各公众号正文覆盖率概览，后台操作收敛为页面右上角单一入口，复用 MpManagePanel。
 */
const WeChatManage = () => {
  const [mps, setMps] = useState([]);
  const [serviceAvailable, setServiceAvailable] = useState(true);
  const [isMockMode, setIsMockMode] = useState(false);
  // 排版方案：grid = 汇总卡片 + 自适应网格；table = 汇总统计条 + 表格列表（默认）
  const [layout, setLayout] = useState('table');

  const checkServiceStatus = async () => {
    try {
      const response = await getWechatStatus();
      if (response?.success) {
        setServiceAvailable(response.data.available);
        setIsMockMode(response.mock === true);
        return response.data.available;
      }
    } catch {
      setServiceAvailable(false);
      setIsMockMode(true);
      return false;
    }
    return true;
  };

  const loadMps = useCallback(async () => {
    try {
      const res = await getWechatMps({ limit: 100 });
      setMps(res?.data || []);
    } catch {
      setMps([]);
    }
  }, []);

  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect
    checkServiceStatus();
    loadMps();
  }, [loadMps]);

  return (
    <div className="wechat-manage-page">
      <PageHeader
        title="公众号管理"
        description="统一查看各公众号的正文覆盖率，需要变更订阅或抓取策略时前往后台操作"
        extra={
          <Button
            type="primary"
            size="large"
            icon={<Link2 size={16} />}
            onClick={() => window.open(getWempUrl(), '_blank')}
          >
            前往后台
          </Button>
        }
      />

      {!serviceAvailable && (
        <Alert
          type="warning"
          showIcon
          style={{ marginBottom: 16 }}
          message={isMockMode ? '当前为演示数据（Mock 模式）' : 'we-mp-rss 服务不可用'}
          description="请确认 we-mp-rss 已启动。公众号数据可能为空。"
        />
      )}

      <div className="wechat-manage-toolbar">
        <Segmented
          value={layout}
          onChange={setLayout}
          options={[
            { label: '卡片视图', value: 'grid', icon: <LayoutGrid size={14} /> },
            { label: '列表视图', value: 'table', icon: <List size={14} /> },
          ]}
        />
      </div>

      <MpManagePanel mps={mps} layout={layout} />

      <style>{`
        .wechat-manage-page { padding: 0 4px; }
        .wechat-manage-toolbar {
          display: flex;
          justify-content: flex-end;
          margin-bottom: 16px;
        }
      `}</style>
    </div>
  );
};

export default WeChatManage;
