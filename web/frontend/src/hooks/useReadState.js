import { useCallback, useEffect, useState } from 'react';

const STORAGE_KEY = 'rss_read_ids';

function loadReadIds() {
  try {
    const raw = localStorage.getItem(STORAGE_KEY);
    return new Set(raw ? JSON.parse(raw) : []);
  } catch {
    return new Set();
  }
}

/**
 * 已读状态（仅前端 localStorage，无后端依赖）。
 * 用于 RSS 内容页的「标记已读 / 只看未读」，文章 id 归一为字符串存储。
 */
export default function useReadState() {
  const [readIds, setReadIds] = useState(loadReadIds);

  useEffect(() => {
    try {
      localStorage.setItem(STORAGE_KEY, JSON.stringify([...readIds]));
    } catch {
      /* 忽略 localStorage 写入异常 */
    }
  }, [readIds]);

  const isRead = useCallback((id) => readIds.has(String(id)), [readIds]);

  const markRead = useCallback((id) => {
    const key = String(id);
    setReadIds((prev) => {
      if (prev.has(key)) return prev;
      const next = new Set(prev);
      next.add(key);
      return next;
    });
  }, []);

  const markReadMany = useCallback((ids) => {
    setReadIds((prev) => {
      const next = new Set(prev);
      let changed = false;
      ids.forEach((id) => {
        const key = String(id);
        if (!next.has(key)) {
          next.add(key);
          changed = true;
        }
      });
      return changed ? next : prev;
    });
  }, []);

  return { readIds, isRead, markRead, markReadMany };
}
