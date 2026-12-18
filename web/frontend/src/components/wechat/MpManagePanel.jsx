import { useEffect, useState } from 'react';
import { Card, Progress, Spin, Empty, Table } from 'antd';
import { getWechatMpStats, wechatAvatarUrl } from '../../services/wechat';

/**
 * 公众号管理面板：展示每个公众号的文章统计（总数 / 有正文 / 无正文）与覆盖率。
 * 统计通过 getWechatMpStats 逐个获取，汇总数据在内存中聚合，不额外发起请求。
 * layout: 'grid' 汇总卡片 + 自适应网格；'table' 汇总统计条 + 表格列表。
 */

// 组件自包含样式（原定义在 WeChat.jsx，拆出独立页面后迁移至此）。
const MP_MANAGE_CSS = `
  /* ------- 顶部汇总统计区 ------- */
  .mp-summary {
    display: grid; grid-template-columns: repeat(auto-fit, minmax(150px, 1fr)); gap: 12px;
    margin-bottom: 18px;
  }
  .mp-summary-item {
    border: 1px solid var(--color-border); border-radius: 10px; background: var(--color-surface);
    padding: 14px 16px; min-width: 0;
  }
  .mp-summary-label {
    font-size: 12px; color: var(--color-text-muted); margin-bottom: 6px;
    display: flex; align-items: center; gap: 6px;
  }
  .mp-summary-value { font-size: 24px; font-weight: 700; line-height: 1.1; color: var(--color-text); }
  .mp-summary-value--danger { color: var(--color-error); }
  .mp-summary-unit { font-size: 12px; font-weight: 500; color: var(--color-text-muted); margin-left: 4px; }
  .mp-summary-bar { margin-top: 10px; }

  /* ------- 卡片网格视图 ------- */
  .mp-manage-grid {
    display: grid; grid-template-columns: repeat(auto-fill, minmax(280px, 1fr)); gap: 16px;
  }
  .mp-manage-card {
    background: var(--color-surface) !important;
    border-color: var(--color-border) !important;
    height: 100%;
  }
  .mp-manage-card .ant-card-body { color: var(--color-text); }
  .mp-manage-card .mp-manage-head { display: flex; gap: 10px; align-items: center; margin-bottom: 10px; }
  .mp-manage-avatar { width: 40px; height: 40px; border-radius: 50%; object-fit: cover; background: var(--color-bg-subtle); flex: 0 0 auto; }
  .mp-manage-avatar--empty { background: var(--color-bg-subtle); }
  .mp-manage-meta { min-width: 0; }
  .mp-manage-name { font-weight: 600; color: var(--color-text); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .mp-manage-desc { font-size: 12px; color: var(--color-text-muted); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .mp-manage-stats { display: flex; gap: 16px; font-size: 13px; margin-bottom: 8px; color: var(--color-text-secondary); }
  .mp-manage-stats b { color: var(--color-text); font-size: 15px; }
  .mp-manage-danger b { color: var(--color-error); }

  /* ------- 表格列表视图 ------- */
  .mp-manage-table .ant-table { background: transparent; }
  .mp-manage-table .ant-table-thead > tr > th {
    background: var(--color-bg-subtle) !important;
    color: var(--color-text-secondary) !important;
    border-bottom: 1px solid var(--color-border) !important;
    font-weight: 600;
  }
  .mp-manage-table .ant-table-tbody > tr > td {
    border-bottom: 1px solid var(--color-border) !important;
    color: var(--color-text-secondary);
  }
  .mp-manage-table .ant-table-tbody > tr:hover > td { background: var(--color-bg-subtle) !important; }
  .mp-manage-table .ant-table-tbody > tr > td b { color: var(--color-text); }
  .mp-manage-table .mp-table-name { display: flex; align-items: center; gap: 10px; min-width: 0; }
  .mp-manage-table .mp-table-meta { min-width: 0; }
  .mp-manage-table .mp-table-desc {
    font-size: 12px; color: var(--color-text-muted);
    overflow: hidden; text-overflow: ellipsis; white-space: nowrap; max-width: 360px;
  }
  .mp-manage-table .ant-table-cell .ant-progress { margin: 0; }
`;

const SummaryCards = ({ count, total, has, no, pct, compact }) => (
  <div className="mp-summary">
    <div className="mp-summary-item">
      <div className="mp-summary-label">公众号总数</div>
      <div className="mp-summary-value">
        {count}
        <span className="mp-summary-unit">个</span>
      </div>
    </div>
    <div className="mp-summary-item">
      <div className="mp-summary-label">文章总数</div>
      <div className="mp-summary-value">
        {total}
        <span className="mp-summary-unit">篇</span>
      </div>
    </div>
    <div className="mp-summary-item">
      <div className="mp-summary-label">有正文</div>
      <div className="mp-summary-value">
        {has}
        <span className="mp-summary-unit">篇</span>
      </div>
    </div>
    <div className="mp-summary-item">
      <div className="mp-summary-label">无正文</div>
      <div className={`mp-summary-value${no > 0 ? ' mp-summary-value--danger' : ''}`}>
        {no}
        <span className="mp-summary-unit">篇</span>
      </div>
    </div>
    <div className="mp-summary-item">
      <div className="mp-summary-label">整体覆盖率</div>
      <div className="mp-summary-value">
        {pct}
        <span className="mp-summary-unit">%</span>
      </div>
      {!compact && (
        <Progress
          className="mp-summary-bar"
          percent={pct}
          size="small"
          showInfo={false}
          status={no > 0 ? 'exception' : 'normal'}
        />
      )}
    </div>
  </div>
);

export default function MpManagePanel({ mps, layout = 'grid' }) {
  const [stats, setStats] = useState({});
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    let cancelled = false;
    // eslint-disable-next-line react-hooks/set-state-in-effect
    setLoading(true);
    Promise.all(
      (mps || []).map((mp) =>
        getWechatMpStats(mp.id)
          .then((r) => [mp.id, (r && r.data) || {}])
          .catch(() => [mp.id, { article_count: 0, has_content_count: 0, no_content_count: 0 }])
      )
    ).then((pairs) => {
      if (cancelled) return;
      const map = {};
      pairs.forEach(([id, s]) => {
        map[id] = s;
      });
      setStats(map);
      setLoading(false);
    });
    return () => {
      cancelled = true;
    };
  }, [mps]);

  if (loading) {
    return (
      <div style={{ textAlign: 'center', marginTop: 56 }}>
        <Spin />
      </div>
    );
  }
  if (!mps || mps.length === 0) {
    return <Empty description="暂无公众号，请先到 we-mp-rss 后台添加" style={{ marginTop: 56 }} />;
  }

  // 汇总数据：复用已拉取的 stats，一次遍历完成聚合，不新增网络请求。
  const summary = (mps || []).reduce(
    (acc, mp) => {
      const s = stats[mp.id] || {};
      acc.total += s.article_count || 0;
      acc.has += s.has_content_count || 0;
      acc.no += s.no_content_count || 0;
      return acc;
    },
    { total: 0, has: 0, no: 0 }
  );
  const overallPct = summary.total ? Math.round((summary.has / summary.total) * 100) : 0;

  const avatarOf = (mp) =>
    mp.avatar ? (
      <img
        src={wechatAvatarUrl(mp.avatar)}
        alt=""
        className="mp-manage-avatar"
        onError={(e) => {
          e.currentTarget.style.visibility = 'hidden';
        }}
      />
    ) : (
      <div className="mp-manage-avatar mp-manage-avatar--empty" />
    );

  const columns = [
    {
      title: '公众号',
      dataIndex: 'name',
      key: 'name',
      render: (_, mp) => (
        <div className="mp-table-name">
          {avatarOf(mp)}
          <div className="mp-table-meta">
            <div className="mp-manage-name" title={mp.name}>{mp.name}</div>
            <div className="mp-table-desc" title={mp.description}>{mp.description || '—'}</div>
          </div>
        </div>
      ),
    },
    {
      title: '文章',
      key: 'total',
      width: 100,
      align: 'right',
      sorter: (a, b) => (stats[a.id]?.article_count || 0) - (stats[b.id]?.article_count || 0),
      render: (_, mp) => <b>{stats[mp.id]?.article_count || 0}</b>,
    },
    {
      title: '有正文',
      key: 'has',
      width: 100,
      align: 'right',
      sorter: (a, b) => (stats[a.id]?.has_content_count || 0) - (stats[b.id]?.has_content_count || 0),
      render: (_, mp) => <b>{stats[mp.id]?.has_content_count || 0}</b>,
    },
    {
      title: '无正文',
      key: 'no',
      width: 100,
      align: 'right',
      sorter: (a, b) => (stats[a.id]?.no_content_count || 0) - (stats[b.id]?.no_content_count || 0),
      render: (_, mp) => {
        const no = stats[mp.id]?.no_content_count || 0;
        return <span className={no > 0 ? 'mp-manage-danger' : ''}><b>{no}</b></span>;
      },
    },
    {
      title: '覆盖率',
      key: 'pct',
      width: 220,
      sorter: (a, b) => {
        const pa = stats[a.id]?.article_count ? stats[a.id].has_content_count / stats[a.id].article_count : 0;
        const pb = stats[b.id]?.article_count ? stats[b.id].has_content_count / stats[b.id].article_count : 0;
        return pa - pb;
      },
      render: (_, mp) => {
        const s = stats[mp.id] || {};
        const total = s.article_count || 0;
        const has = s.has_content_count || 0;
        const no = s.no_content_count || 0;
        const pct = total ? Math.round((has / total) * 100) : 0;
        return (
          <div style={{ display: 'flex', alignItems: 'center', gap: 10 }}>
            <Progress percent={pct} size="small" status="normal" showInfo={false} style={{ flex: 1, minWidth: 80 }} />
            <span style={{ fontWeight: 600, color: no > 0 ? 'var(--color-error)' : 'var(--color-text)', whiteSpace: 'nowrap' }}>
              {pct}%
            </span>
          </div>
        );
      },
    },
  ];

  return (
    <>
      <style>{MP_MANAGE_CSS}</style>

      <SummaryCards
        count={mps.length}
        total={summary.total}
        has={summary.has}
        no={summary.no}
        pct={overallPct}
        compact={layout === 'table'}
      />

      {layout === 'table' ? (
        <Table
          className="mp-manage-table"
          rowKey="id"
          columns={columns}
          dataSource={mps}
          pagination={false}
          scroll={{ x: 780 }}
        />
      ) : (
        <div className="mp-manage-grid">
          {mps.map((mp) => {
            const s = stats[mp.id] || {};
            const total = s.article_count || 0;
            const has = s.has_content_count || 0;
            const no = s.no_content_count || 0;
            const pct = total ? Math.round((has / total) * 100) : 0;
            const needFix = no > 0;
            return (
              <Card key={mp.id} className="mp-manage-card" size="small">
                <div className="mp-manage-head">
                  {avatarOf(mp)}
                  <div className="mp-manage-meta">
                    <div className="mp-manage-name" title={mp.name}>
                      {mp.name}
                    </div>
                    <div className="mp-manage-desc" title={mp.description}>
                      {mp.description || ''}
                    </div>
                  </div>
                </div>
                <div className="mp-manage-stats">
                  <span>
                    文章 <b>{total}</b>
                  </span>
                  <span>
                    有正文 <b>{has}</b>
                  </span>
                  <span className={needFix ? 'mp-manage-danger' : ''}>
                    无正文 <b>{no}</b>
                  </span>
                </div>
                <div style={{ display: 'flex', alignItems: 'center', gap: 10 }}>
                  <Progress percent={pct} size="small" status="normal" showInfo={false} style={{ flex: 1 }} />
                  <span style={{ fontWeight: 600, color: needFix ? 'var(--color-error)' : 'var(--color-text)', fontSize: 13 }}>
                    {pct}%
                  </span>
                </div>
              </Card>
            );
          })}
        </div>
      )}
    </>
  );
}
