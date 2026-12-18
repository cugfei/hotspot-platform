import { useEffect, useState, useCallback, useMemo } from 'react';
import { Card, Empty, Spin, DatePicker } from 'antd';
import { FileTextOutlined, DownOutlined, LinkOutlined } from '@ant-design/icons';
import dayjs from 'dayjs';
import { getHtmlReportList, getHtmlReportUrl } from '../services/aiAnalysis';

/**
 * 热榜 HTML 报告页面
 *
 * 左侧：按日期分组的 HTML 报告文件列表（可折叠 + 搜索过滤）
 * 右侧：点击后在右侧预览 HTML 内容（通过 iframe 加载完整保留原始样式）
 */
export default function AIAnalysis() {
  const [loading, setLoading] = useState(false);
  const [groups, setGroups] = useState([]);
  const [total, setTotal] = useState(0);
  const [selectedPath, setSelectedPath] = useState(null);
  const [previewLoading, setPreviewLoading] = useState(false);

  // 折叠 / 日期筛选状态
  const [collapsed, setCollapsed] = useState(() => new Set());
  const [selectedDate, setSelectedDate] = useState(null);

  // ========== 数据加载 ==========

  const loadReports = useCallback(async () => {
    setLoading(true);
    try {
      const res = await getHtmlReportList({ limit: 500 });
      if (res?.success) {
        const loadedGroups = res?.data?.groups || [];
        setGroups(loadedGroups);
        setTotal(res?.data?.total || 0);

        // 默认选中第一个报告
        if (loadedGroups.length > 0 && loadedGroups[0]?.items?.length > 0) {
          const firstItem = loadedGroups[0].items[0];
          setSelectedPath((current) => current || firstItem.path);
        }
      }
    } catch (err) {
      console.error('加载 HTML 报告列表失败:', err);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    loadReports();
  }, [loadReports]);

  // ========== 派生：日期筛选 + 日期统计 ==========

  const availableDates = useMemo(() => groups.map((g) => g.date), [groups]);

  const filteredGroups = useMemo(() => {
    if (!selectedDate) return groups;
    return groups.filter((g) => g.date === selectedDate);
  }, [groups, selectedDate]);

  const filteredTotal = useMemo(
    () => filteredGroups.reduce((acc, g) => acc + g.items.length, 0),
    [filteredGroups]
  );

  const dateCount = useMemo(() => availableDates.length, [availableDates]);

  // ========== 事件处理 ==========

  const handleSelect = useCallback((path) => {
    setPreviewLoading(true);
    setSelectedPath(path);
  }, []);

  const toggleCollapse = useCallback((date) => {
    setCollapsed((prev) => {
      const next = new Set(prev);
      if (next.has(date)) next.delete(date);
      else next.add(date);
      return next;
    });
  }, []);

  // ========== 辅助 ==========

  const formatDateLabel = (dateStr) => {
    const d = new Date(dateStr + 'T00:00:00');
    const today = new Date();
    const isToday = d.toDateString() === today.toDateString();
    const yesterday = new Date(today.getTime() - 24 * 60 * 60 * 1000);
    const isYesterday = d.toDateString() === yesterday.toDateString();
    if (isToday) return `${dateStr} · 今天`;
    if (isYesterday) return `${dateStr} · 昨天`;
    return dateStr;
  };

  const formatSize = (bytes) => {
    if (!bytes && bytes !== 0) return '';
    if (bytes < 1024) return `${bytes} B`;
    if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
    return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
  };

  // 从 selectedPath (YYYY-MM-DD/HH-MM.html) 解析日期与时间
  const parseSelected = useMemo(() => {
    if (!selectedPath) return null;
    const [datePart, timeFile] = selectedPath.split('/');
    const time = timeFile ? timeFile.replace(/\.html$/, '').replace('-', ':') : '';
    return { date: datePart, time };
  }, [selectedPath]);

  // ========== 渲染 ==========

  if (loading && groups.length === 0) {
    return (
      <div className="html-report-page">
        <Card bordered={false} style={{ height: '100%', minHeight: 'calc(100vh - 200px)', textAlign: 'center', padding: '32px 16px' }}>
          <Spin tip="正在加载报告列表..." size="large">
            <div style={{ padding: 60 }} />
          </Spin>
        </Card>
      </div>
    );
  }

  if (!loading && groups.length === 0) {
    return (
      <div className="html-report-page">
        <Card bordered={false} style={{ textAlign: 'center', padding: '60px 16px', height: '100%', minHeight: 'calc(100vh - 200px)' }}>
          <Empty
            description={
              <div style={{ color: 'var(--color-text-secondary)' }}>
                <FileTextOutlined style={{ fontSize: 40, color: 'var(--color-text-muted)', display: 'block', margin: '16px auto' }} />
                <div style={{ fontSize: 16, marginTop: 8, textAlign: 'center' }}>暂无热榜报告</div>
                <div style={{ fontSize: 12, color: 'var(--color-text-muted)', marginTop: 8, textAlign: 'center' }}>
                  等待生成并保存热榜数据后将自动显示
                </div>
              </div>
            }
          />
        </Card>
      </div>
    );
  }

  return (
    <div className="html-report-page">
      <div className="html-report-container">
        {/* 左侧：报告列表 */}
        <aside className="html-report-sidebar">
          <div className="html-report-header">
            <h1 className="html-report-title">
              <FileTextOutlined className="html-report-title-icon" />
              <span>热榜分析报告</span>
            </h1>
            <div className="html-report-stats">
              <span className="html-report-pill html-report-pill--primary">{dateCount} 天</span>
              <span className="html-report-pill html-report-pill--cta">{selectedDate ? filteredTotal : total} 份</span>
            </div>

            <DatePicker
              className="html-report-datepicker"
              value={selectedDate ? dayjs(selectedDate) : null}
              onChange={(d) => setSelectedDate(d ? d.format('YYYY-MM-DD') : null)}
              placeholder="选择日期筛选"
              allowClear
              format="YYYY-MM-DD"
              inputReadOnly
              disabledDate={(current) => current && !availableDates.includes(current.format('YYYY-MM-DD'))}
              popupClassName="html-report-datepicker-popup"
              aria-label="按日期筛选报告"
            />
          </div>

          <div className="html-report-scroll">
            {filteredGroups.length === 0 ? (
              <div className="html-report-empty">
                <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="未找到匹配的报告" />
              </div>
            ) : (
              filteredGroups.map((group) => {
                const isCollapsed = collapsed.has(group.date);
                return (
                  <section key={group.date} className="html-report-date-group">
                    <button
                      type="button"
                      className="html-report-date-head"
                      onClick={() => toggleCollapse(group.date)}
                      aria-expanded={!isCollapsed}
                    >
                      <DownOutlined
                        className={"html-report-date-caret" + (isCollapsed ? " html-report-date-caret--collapsed" : "")}
                      />
                      <span className="html-report-date-label">{formatDateLabel(group.date)}</span>
                      <span className="html-report-date-count">{group.items.length} 份</span>
                    </button>

                    {!isCollapsed && (
                      <div className="html-report-item-list">
                        {group.items.map((item) => {
                          const active = selectedPath === item.path;
                          return (
                            <div
                              key={item.path}
                              className={"html-report-item" + (active ? " html-report-item--active" : "")}
                              onClick={() => handleSelect(item.path)}
                              role="button"
                              tabIndex={0}
                              aria-current={active ? 'true' : undefined}
                              onKeyDown={(e) => {
                                if (e.key === 'Enter' || e.key === ' ') {
                                  e.preventDefault();
                                  handleSelect(item.path);
                                }
                              }}
                            >
                              <div className="html-report-item-main">
                                <div className="html-report-item-time">{item.time}</div>
                                <div className="html-report-item-meta">{formatSize(item.size)}</div>
                              </div>
                            </div>
                          );
                        })}
                      </div>
                    )}
                  </section>
                );
              })
            )}
          </div>
        </aside>

        {/* 右侧：报告预览 */}
        <div className="html-report-content">
          {selectedPath ? (
            <div className="html-report-frame-wrapper">
              <div className="html-report-frame-header">
                <div className="html-report-frame-meta">
                  {parseSelected && (
                    <>
                      <span className="html-report-frame-date">{parseSelected.date}</span>
                      <span className="html-report-frame-time">{parseSelected.time}</span>
                    </>
                  )}
                  <span className="html-report-frame-pill">{formatSize(
                    (() => {
                      for (const g of groups) {
                        const found = g.items.find((i) => i.path === selectedPath);
                        if (found) return found.size;
                      }
                      return undefined;
                    })()
                  )}</span>
                </div>
                <span className="html-report-frame-subtitle">热榜内容预览</span>
                <a
                  className="html-report-frame-open"
                  href={getHtmlReportUrl(selectedPath)}
                  target="_blank"
                  rel="noopener noreferrer"
                  title="在新窗口打开"
                >
                  <LinkOutlined /> 新窗口
                </a>
              </div>
              {previewLoading && (
                <div className="html-report-frame-spinner">
                  <Spin size="large" tip="加载报告中..." />
                </div>
              )}
              <iframe
                key={selectedPath}
                className="html-report-iframe"
                src={getHtmlReportUrl(selectedPath)}
                onLoad={() => setPreviewLoading(false)}
                title={selectedPath}
                sandbox="allow-same-origin allow-scripts allow-popups"
              />
            </div>
          ) : (
            <Card bordered={false} style={{ height: '100%' }}>
              <Empty description="请选择一份报告查看" style={{ marginTop: 100 }} />
            </Card>
          )}
        </div>
      </div>

      <style>{`
        .html-report-page {
          width: 100%;
          height: calc(100vh - 200px);
          min-height: 500px;
          background: var(--color-surface);
          border-radius: var(--radius-lg);
          overflow: hidden;
          display: flex;
          flex-direction: column;
        }

        .html-report-container {
          display: flex;
          height: 100%;
          min-height: 500px;
          border: 1px solid var(--color-border);
          border-radius: var(--radius-lg);
          overflow: hidden;
        }

        /* ===== 左侧侧栏 ===== */
        .html-report-sidebar {
          width: 288px;
          min-width: 240px;
          flex-shrink: 0;
          border-right: 1px solid var(--color-border);
          background: var(--color-bg);
          display: flex;
          flex-direction: column;
        }

        .html-report-header {
          padding: 18px 18px 14px;
          border-bottom: 1px solid var(--color-border);
          background: var(--color-surface);
        }

        .html-report-title {
          display: flex;
          align-items: center;
          gap: 8px;
          font-family: var(--font-heading);
          font-size: 18px;
          font-weight: 600;
          line-height: 1.25;
          color: var(--color-text);
          margin: 0 0 12px;
        }

        .html-report-title-icon {
          color: var(--color-primary);
          font-size: 18px;
        }

        .html-report-stats {
          display: flex;
          gap: 8px;
          margin-bottom: 12px;
        }

        .html-report-pill {
          display: inline-flex;
          align-items: center;
          border-radius: 999px;
          padding: 2px 12px;
          font-size: 12px;
          font-weight: 500;
          line-height: 20px;
        }
        .html-report-pill--primary {
          color: var(--color-primary);
          background: var(--color-primary-soft);
        }
        .html-report-pill--cta {
          color: var(--color-cta-hover);
          background: rgba(224, 161, 0, 0.12);
        }

        .html-report-datepicker {
          width: 100%;
          border-radius: var(--radius-md);
          border-color: var(--color-border);
          background: var(--color-bg);
          transition: border-color 0.15s var(--ease-out), box-shadow 0.15s var(--ease-out);
        }
        .html-report-datepicker .ant-picker-input > input {
          font-family: var(--font-body);
          font-size: 13px;
          color: var(--color-text);
        }
        .html-report-datepicker .ant-picker-input > input::placeholder {
          color: var(--color-text-muted);
        }
        .html-report-datepicker.ant-picker-focused {
          border-color: var(--color-primary) !important;
          box-shadow: 0 0 0 3px var(--color-primary-soft) !important;
        }
        .html-report-datepicker .ant-picker-suffix {
          color: var(--color-text-muted);
        }
        .html-report-datepicker-popup .ant-picker-cell-selected .ant-picker-cell-inner,
        .html-report-datepicker-popup .ant-picker-cell-selected:hover .ant-picker-cell-inner {
          background: var(--color-primary) !important;
        }
        .html-report-datepicker-popup .ant-picker-cell-today .ant-picker-cell-inner::before {
          border-color: var(--color-primary) !important;
        }

        .html-report-scroll {
          flex: 1;
          overflow-y: auto;
        }

        .html-report-empty {
          padding: 40px 16px;
        }

        /* ===== 日期分组 ===== */
        .html-report-date-group {
          padding: 4px 0;
        }

        .html-report-date-head {
          width: 100%;
          display: flex;
          align-items: center;
          gap: 8px;
          padding: 10px 18px 8px;
          background: transparent;
          border: none;
          cursor: pointer;
          font-family: var(--font-body);
          text-align: left;
          color: var(--color-text-secondary);
          border-top: 1px solid var(--color-border);
          transition: background-color 0.15s var(--ease-out);
        }
        .html-report-date-head:first-child {
          border-top: none;
        }
        .html-report-date-head:hover {
          background: var(--color-bg-subtle);
        }
        .html-report-date-head:focus-visible {
          outline: var(--focus-ring);
          outline-offset: -2px;
        }

        .html-report-date-caret {
          font-size: 11px;
          color: var(--color-text-muted);
          transition: transform 0.18s var(--ease-out);
        }
        .html-report-date-caret--collapsed {
          transform: rotate(-90deg);
        }

        .html-report-date-label {
          flex: 1;
          font-size: 13px;
          font-weight: 600;
          letter-spacing: 0.01em;
          color: var(--color-text);
        }

        .html-report-date-count {
          font-size: 12px;
          color: var(--color-text-muted);
        }

        .html-report-item-list {
          padding-bottom: 6px;
        }

        /* ===== 报告条目 ===== */
        .html-report-item {
          position: relative;
          padding: 10px 18px 10px 22px;
          cursor: pointer;
          transition: background-color 0.15s var(--ease-out);
        }
        .html-report-item::before {
          content: "";
          position: absolute;
          left: 12px;
          top: 8px;
          bottom: 8px;
          width: 3px;
          border-radius: 999px;
          background: transparent;
          transition: background-color 0.15s var(--ease-out);
        }
        .html-report-item:hover {
          background: var(--color-bg-subtle);
        }
        .html-report-item:focus-visible {
          outline: var(--focus-ring);
          outline-offset: -2px;
        }

        .html-report-item--active {
          background: var(--color-primary-soft);
        }
        .html-report-item--active::before {
          background: var(--color-primary);
        }
        .html-report-item--active .html-report-item-time {
          color: var(--color-primary);
        }

        .html-report-item-main {
          display: flex;
          justify-content: space-between;
          align-items: center;
          gap: 8px;
        }

        .html-report-item-time {
          font-size: 14px;
          font-weight: 500;
          color: var(--color-text);
        }

        .html-report-item-meta {
          font-size: 12px;
          color: var(--color-text-muted);
          flex: 0 0 auto;
        }

        /* ===== 右侧预览 ===== */
        .html-report-content {
          flex: 1;
          min-width: 0;
          background: var(--color-bg);
          display: flex;
          flex-direction: column;
        }

        .html-report-frame-wrapper {
          position: relative;
          width: 100%;
          height: 100%;
          display: flex;
          flex-direction: column;
        }

        .html-report-frame-header {
          padding: 12px 20px;
          background: var(--color-surface);
          border-bottom: 1px solid var(--color-border);
          display: flex;
          align-items: center;
          gap: 14px;
          flex-shrink: 0;
        }

        .html-report-frame-meta {
          display: flex;
          align-items: baseline;
          gap: 10px;
          flex: 1;
          min-width: 0;
        }

        .html-report-frame-date {
          font-family: var(--font-heading);
          font-size: 17px;
          font-weight: 600;
          color: var(--color-text);
        }

        .html-report-frame-time {
          font-family: var(--font-heading);
          font-size: 17px;
          font-weight: 600;
          color: var(--color-primary);
        }

        .html-report-frame-pill {
          font-size: 12px;
          font-weight: 500;
          color: var(--color-text-secondary);
          background: var(--color-bg-subtle);
          border-radius: 999px;
          padding: 2px 10px;
          align-self: center;
        }

        .html-report-frame-subtitle {
          font-size: 12px;
          color: var(--color-text-muted);
          flex: 0 0 auto;
        }

        .html-report-frame-open {
          flex: 0 0 auto;
          display: inline-flex;
          align-items: center;
          gap: 4px;
          font-size: 13px;
          color: var(--color-primary);
          text-decoration: none;
          padding: 4px 10px;
          border: 1px solid var(--color-primary-border);
          border-radius: var(--radius-md);
          transition: background-color 0.15s var(--ease-out);
        }
        .html-report-frame-open:hover {
          background: var(--color-primary-soft);
        }

        .html-report-frame-spinner {
          position: absolute;
          top: 49px;
          left: 0;
          right: 0;
          bottom: 0;
          display: flex;
          align-items: center;
          justify-content: center;
          background: rgba(252, 238, 236, 0.85);
          z-index: 10;
        }

        .html-report-iframe {
          width: 100%;
          height: calc(100% - 49px);
          border: none;
          background: var(--color-surface);
          flex: 1;
        }

        /* ===== 响应式适配 ===== */
        @media (max-width: 768px) {
          .html-report-container {
            flex-direction: column;
          }
          .html-report-sidebar {
            width: 100%;
            height: auto;
            min-width: 0;
            border-right: none;
            border-bottom: 1px solid var(--color-border);
          }
          .html-report-scroll {
            max-height: 300px;
          }
          .html-report-page {
            min-height: 600px;
          }
        }

        @media (prefers-reduced-motion: reduce) {
          .html-report-date-caret,
          .html-report-item,
          .html-report-date-head,
          .html-report-datepicker,
          .html-report-frame-open {
            transition: none !important;
          }
        }
      `}</style>
    </div>
  );
}
