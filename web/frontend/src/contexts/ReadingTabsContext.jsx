import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState } from 'react';

const STORAGE_KEY = 'hotspot-platform-reading-tabs';
const MAX_TABS = 30;

/**
 * 阅读标签全局上下文。
 * 维护有序的已打开文章标签数组 tabs 与 activeId。
 * - id：文章路由标识（url_norm 原始串，或 wechat-/rss- 前缀 id），与 /articles/:id 解码后一致
 * - title：展示标题（加载中显示「加载中…」）
 * - platform：平台名，用于标签徽标
 * - sourceDate：来源日期，写入 query 供 ArticleDetail 拉取
 *
 * 持久化只存轻量描述符（不含正文），刷新后恢复标签与激活态，正文由 ArticleDetail 按 id 重新拉取。
 */
const ReadingTabsContext = createContext(null);

function loadState() {
  try {
    const raw = localStorage.getItem(STORAGE_KEY);
    if (!raw) return { tabs: [], activeId: null };
    const parsed = JSON.parse(raw);
    if (parsed && Array.isArray(parsed.tabs)) {
      return { tabs: parsed.tabs.slice(0, MAX_TABS), activeId: parsed.activeId || null };
    }
  } catch {
    /* 忽略损坏数据 */
  }
  return { tabs: [], activeId: null };
}

export function ReadingTabsProvider({ children }) {
  const initial = useRef(loadState());
  const [tabs, setTabs] = useState(initial.current.tabs);
  const [activeId, setActiveId] = useState(initial.current.activeId);
  const saveTimer = useRef(null);

  // 防抖持久化，避免高频路由变化造成的 localStorage 抖动
  useEffect(() => {
    if (saveTimer.current) clearTimeout(saveTimer.current);
    saveTimer.current = setTimeout(() => {
      try {
        localStorage.setItem(STORAGE_KEY, JSON.stringify({ tabs, activeId }));
      } catch {
        /* 忽略写入异常 */
      }
    }, 250);
    return () => {
      if (saveTimer.current) clearTimeout(saveTimer.current);
    };
  }, [tabs, activeId]);

  // 打开/激活一个标签：已存在则提升到末尾并补全信息，否则新增
  const openTab = useCallback((tab) => {
    if (!tab || !tab.id) return;
    setTabs((prev) => {
      const idx = prev.findIndex((t) => t.id === tab.id);
      if (idx >= 0) {
        const existing = prev[idx];
        const merged = {
          ...existing,
          ...(tab.title ? { title: tab.title } : {}),
          ...(tab.platform ? { platform: tab.platform } : {}),
          ...(tab.sourceDate ? { sourceDate: tab.sourceDate } : {}),
        };
        if (idx === prev.length - 1) {
          return prev.map((t) => (t.id === tab.id ? merged : t));
        }
        const next = prev.filter((t) => t.id !== tab.id);
        next.push(merged);
        return next;
      }
      const created = {
        id: tab.id,
        title: tab.title || '加载中…',
        platform: tab.platform,
        sourceDate: tab.sourceDate,
      };
      return [...prev, created].slice(-MAX_TABS);
    });
    setActiveId(tab.id);
  }, []);

  // 直接打开未登记 URL（如手动输入/外链）时补登；已存在则跳过
  const ensureTab = useCallback((tab) => {
    if (!tab || !tab.id) return;
    setTabs((prev) => {
      if (prev.some((t) => t.id === tab.id)) return prev;
      return [
        ...prev,
        { id: tab.id, title: tab.title || '加载中…', platform: tab.platform, sourceDate: tab.sourceDate },
      ].slice(-MAX_TABS);
    });
    setActiveId(tab.id);
  }, []);

  // 文章加载完成后补全标题/平台
  const updateTab = useCallback((id, patch) => {
    if (!id || !patch) return;
    setTabs((prev) => prev.map((t) => (t.id === id ? { ...t, ...patch } : t)));
  }, []);

  const removeTab = useCallback((id) => {
    setTabs((prev) => prev.filter((t) => t.id !== id));
  }, []);

  const removeOthers = useCallback((id) => {
    setTabs((prev) => prev.filter((t) => t.id === id));
  }, []);

  const removeAll = useCallback(() => {
    setTabs([]);
  }, []);

  const value = useMemo(
    () => ({ tabs, activeId, openTab, ensureTab, updateTab, removeTab, removeOthers, removeAll, setActiveId }),
    [tabs, activeId, openTab, ensureTab, updateTab, removeTab, removeOthers, removeAll]
  );

  return <ReadingTabsContext.Provider value={value}>{children}</ReadingTabsContext.Provider>;
}

export function useReadingTabs() {
  const ctx = useContext(ReadingTabsContext);
  if (!ctx) throw new Error('useReadingTabs must be used within ReadingTabsProvider');
  return ctx;
}
