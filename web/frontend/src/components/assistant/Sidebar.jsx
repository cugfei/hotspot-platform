import { useState, useMemo, useCallback, useEffect, useRef, memo } from 'react';
import { Plus, Search, MessageSquare, Trash2, ChevronLeft, ChevronRight, Clock, CheckSquare, Square, X } from 'lucide-react';
import './Sidebar.css';

/** 小屏断点：低于此宽度自动折叠侧边栏 */
const MOBILE_BREAKPOINT = 768;

const formatRelativeTime = (dateString) => {
  if (!dateString) return '';

  const date = new Date(dateString);
  const now = new Date();
  const diffMs = now - date;
  const diffMins = Math.floor(diffMs / (1000 * 60));
  const diffHours = Math.floor(diffMs / (1000 * 60 * 60));
  const diffDays = Math.floor(diffMs / (1000 * 60 * 60 * 24));

  if (diffMins < 1) return '刚刚';
  if (diffMins < 60) return `${diffMins}分钟前`;
  if (diffHours < 24) return `今天 ${date.getHours().toString().padStart(2, '0')}:${date.getMinutes().toString().padStart(2, '0')}`;
  if (diffDays === 1) return '昨天';
  if (diffDays < 7) return `${diffDays}天前`;

  return `${(date.getMonth() + 1).toString().padStart(2, '0')}-${date.getDate().toString().padStart(2, '0')}`;
};

const SessionItem = memo(({ session, isActive, onSelect, onDelete, manageMode, selected, onToggleSelect }) => {
  const [isHovered, setIsHovered] = useState(false);
  const title = session.title || '新对话';

  const handleClick = useCallback(() => {
    if (manageMode) {
      onToggleSelect(session.id);
    } else {
      onSelect(session);
    }
  }, [manageMode, session.id, onSelect, onToggleSelect]);

  const handleDelete = useCallback((e) => {
    e.stopPropagation();
    onDelete(session.id);
  }, [session.id, onDelete]);

  const handleCheckboxClick = useCallback((e) => {
    e.stopPropagation();
    onToggleSelect(session.id);
  }, [session.id, onToggleSelect]);

  return (
    <div
      className={`sidebar-session-item ${isActive && !manageMode ? 'sidebar-session-item--active' : ''} ${selected ? 'sidebar-session-item--selected' : ''}`}
      onClick={handleClick}
      onMouseEnter={() => setIsHovered(true)}
      onMouseLeave={() => setIsHovered(false)}
    >
      {manageMode && (
        <button
          className="sidebar-session-item__checkbox"
          onClick={handleCheckboxClick}
          title={selected ? '取消选择' : '选择'}
          aria-pressed={selected}
        >
          {selected ? <CheckSquare size={16} /> : <Square size={16} />}
        </button>
      )}
      <div className="sidebar-session-item__content">
        <MessageSquare size={16} className="sidebar-session-item__icon" />
        <div className="sidebar-session-item__info">
          <div className="sidebar-session-item__title" title={title}>
            {title}
          </div>
          <div className="sidebar-session-item__meta">
            <Clock size={12} />
            <span>{formatRelativeTime(session.updated_at)}</span>
            {session.message_count !== undefined && (
              <>
                <span className="sidebar-session-item__divider">·</span>
                <span>{session.message_count}条消息</span>
              </>
            )}
          </div>
        </div>
      </div>
      {!manageMode && isHovered && (
        <button
          className="sidebar-session-item__delete"
          onClick={handleDelete}
          title="删除会话"
        >
          <Trash2 size={14} />
        </button>
      )}
    </div>
  );
});

SessionItem.displayName = 'SessionItem';

const Sidebar = ({
  sessions = [],
  activeSessionId = null,
  onSessionSelect,
  onNewChat,
  onDeleteSession,
  onBatchDeleteSessions,
  collapsed = false,
  onToggleCollapse
}) => {
  const [searchQuery, setSearchQuery] = useState('');
  const [focusedIndex, setFocusedIndex] = useState(-1);
  const [manageMode, setManageMode] = useState(false);
  const [selectedIds, setSelectedIds] = useState([]);
  const searchInputRef = useRef(null);
  const sessionsListRef = useRef(null);

  const filteredSessions = useMemo(() => {
    if (!searchQuery.trim()) return sessions;

    const query = searchQuery.toLowerCase();
    return sessions.filter(session =>
      (session.title || '').toLowerCase().includes(query)
    );
  }, [sessions, searchQuery]);

  const handleKeyDown = useCallback((e) => {
    if (collapsed || filteredSessions.length === 0) return;

    switch (e.key) {
      case 'ArrowDown':
        e.preventDefault();
        setFocusedIndex(prev =>
          prev < filteredSessions.length - 1 ? prev + 1 : prev
        );
        break;
      case 'ArrowUp':
        e.preventDefault();
        setFocusedIndex(prev => prev > 0 ? prev - 1 : -1);
        break;
      case 'Enter':
        e.preventDefault();
        if (focusedIndex >= 0 && focusedIndex < filteredSessions.length) {
          onSessionSelect?.(filteredSessions[focusedIndex]);
        }
        break;
      default:
        break;
    }
  }, [collapsed, filteredSessions, focusedIndex, onSessionSelect]);

  useEffect(() => {
    if (focusedIndex >= 0 && sessionsListRef.current) {
      const items = sessionsListRef.current.querySelectorAll('.sidebar-session-item');
      if (items[focusedIndex]) {
        items[focusedIndex].scrollIntoView({ block: 'nearest', behavior: 'smooth' });
      }
    }
  }, [focusedIndex]);

  useEffect(() => {
    setFocusedIndex(-1);
  }, [searchQuery]);

  // 退出管理态时清空选择
  const toggleManageMode = useCallback(() => {
    setManageMode((prev) => {
      if (prev) setSelectedIds([]);
      return !prev;
    });
  }, []);

  const toggleSelect = useCallback((id) => {
    setSelectedIds((prev) =>
      prev.includes(id) ? prev.filter((x) => x !== id) : [...prev, id]
    );
  }, []);

  const selectAll = useCallback(() => {
    setSelectedIds(filteredSessions.map((s) => s.id));
  }, [filteredSessions]);

  const clearSelection = useCallback(() => setSelectedIds([]), []);

  const handleBatchDelete = useCallback(async () => {
    if (selectedIds.length === 0) return;
    if (!window.confirm(`确定要删除选中的 ${selectedIds.length} 个会话吗？此操作不可撤销。`)) {
      return;
    }
    try {
      await onBatchDeleteSessions?.(selectedIds);
      setSelectedIds([]);
      setManageMode(false);
    } catch (error) {
      console.error('批量删除会话失败:', error);
    }
  }, [selectedIds, onBatchDeleteSessions]);

  // 小屏自动折叠：监听窗口宽度变化，低于断点时自动收起侧边栏
  useEffect(() => {
    const checkWidth = () => {
      if (window.innerWidth < MOBILE_BREAKPOINT && !collapsed) {
        onToggleCollapse?.();
      }
    };
    checkWidth();
    window.addEventListener('resize', checkWidth);
    return () => window.removeEventListener('resize', checkWidth);
  }, [collapsed, onToggleCollapse]);

  return (
    <aside
      className={`sidebar ${collapsed ? 'sidebar--collapsed' : ''} ${manageMode ? 'sidebar--manage' : ''}`}
      onKeyDown={handleKeyDown}
      tabIndex={-1}
    >
      <div className="sidebar__header">
        {!collapsed && (
          <button className="sidebar__new-chat-btn" onClick={onNewChat}>
            <Plus size={20} />
            <span>新建对话</span>
          </button>
        )}
        {collapsed && (
          <button className="sidebar__new-chat-btn sidebar__new-chat-btn--icon-only" onClick={onNewChat} title="新建对话">
            <Plus size={20} />
          </button>
        )}
      </div>

      {!collapsed && (
        <div className="sidebar__search">
          <Search size={16} className="sidebar__search-icon" aria-hidden="true" />
          <input
            ref={searchInputRef}
            type="text"
            className="sidebar__search-input"
            placeholder="搜索历史会话..."
            aria-label="搜索历史会话"
            value={searchQuery}
            onChange={(e) => setSearchQuery(e.target.value)}
          />
          <button
            type="button"
            className={`sidebar__manage-btn ${manageMode ? 'sidebar__manage-btn--active' : ''}`}
            onClick={toggleManageMode}
            aria-label={manageMode ? '退出批量管理' : '批量管理'}
            aria-pressed={manageMode}
            title={manageMode ? '退出批量管理' : '批量管理'}
          >
            {manageMode ? <X size={16} /> : <CheckSquare size={16} />}
          </button>
        </div>
      )}

      <div className="sidebar__sessions" ref={sessionsListRef}>
        {collapsed ? (
          <div className="sidebar__collapsed-hint">
            <MessageSquare size={20} />
          </div>
        ) : filteredSessions.length === 0 ? (
          <div className="sidebar__empty">
            {searchQuery ? '没有找到匹配的会话' : '暂无历史会话'}
          </div>
        ) : (
          filteredSessions.map((session, index) => (
            <SessionItem
              key={session.id}
              session={session}
              isActive={session.id === activeSessionId}
              index={index}
              isFocused={index === focusedIndex}
              manageMode={manageMode}
              selected={selectedIds.includes(session.id)}
              onSelect={onSessionSelect}
              onDelete={onDeleteSession}
              onToggleSelect={toggleSelect}
            />
          ))
        )}
      </div>

      {!collapsed && manageMode && (
        <div className="sidebar__batch-bar">
          <div className="sidebar__batch-info">
            已选 <strong>{selectedIds.length}</strong> 个
          </div>
          <div className="sidebar__batch-actions">
            <button className="sidebar__batch-link" onClick={selectAll}>全选</button>
            <button className="sidebar__batch-link" onClick={clearSelection}>清空</button>
            <button
              className="sidebar__batch-delete"
              onClick={handleBatchDelete}
              disabled={selectedIds.length === 0}
            >
              <Trash2 size={14} />
              删除
            </button>
          </div>
        </div>
      )}

      <div className="sidebar__footer">
        <button
          className="sidebar__toggle-btn"
          onClick={onToggleCollapse}
          title={collapsed ? '展开侧边栏' : '折叠侧边栏'}
        >
          {collapsed ? <ChevronRight size={18} /> : <ChevronLeft size={18} />}
          {!collapsed && <span>收起</span>}
        </button>
      </div>
    </aside>
  );
};

export default memo(Sidebar);
