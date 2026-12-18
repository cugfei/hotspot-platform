import { useCallback, useRef, useEffect, useState } from 'react';
import { useLocation } from 'react-router-dom';

const STATE_KEY_PREFIX = 'page_state_';

function serialize(value) {
  if (value === null || value === undefined) return null;
  return JSON.stringify(value);
}

function deserialize(str) {
  if (!str) return null;
  try {
    return JSON.parse(str);
  } catch {
    return null;
  }
}

export function usePageState(pageId, options = {}) {
  const {
    stateFields = [],
    ttl = 30 * 60 * 1000,
    restoreOnBack = true,
    getSnapshot,
  } = options;

  const storageKey = STATE_KEY_PREFIX + pageId;
  const location = useLocation();
  const locationRef = useRef(location);
  locationRef.current = location;
  const isRestoringRef = useRef(false);
  const getSnapshotRef = useRef(getSnapshot);
  getSnapshotRef.current = getSnapshot;

  const saveState = useCallback((stateSnapshot) => {
    try {
      const payload = {
        ...stateSnapshot,
        _savedAt: Date.now(),
        _fromPath: locationRef.current.pathname,
      };
      sessionStorage.setItem(storageKey, serialize(payload));
    } catch (e) {
      console.warn('[usePageState] 保存状态失败:', e);
    }
  }, [storageKey]);

  const loadState = useCallback(() => {
    try {
      const raw = sessionStorage.getItem(storageKey);
      if (!raw) return null;
      const payload = deserialize(raw);
      if (!payload) return null;

      if (Date.now() - payload._savedAt > ttl) {
        sessionStorage.removeItem(storageKey);
        return null;
      }
      return payload;
    } catch (e) {
      console.warn('[usePageState] 读取状态失败:', e);
      return null;
    }
  }, [storageKey, ttl]);

  const clearState = useCallback(() => {
    sessionStorage.removeItem(storageKey);
  }, [storageKey]);

  // 自动保存：组件卸载时若提供了 getSnapshot，则保存离开时的确切状态
  // （筛选/选中/日期/分页/滚动等），使浏览器返回与页面自定义返回按钮均能恢复。
  useEffect(() => {
    return () => {
      if (typeof getSnapshotRef.current === 'function') {
        try {
          saveState(getSnapshotRef.current());
        } catch (e) {
          console.warn('[usePageState] 卸载保存状态失败:', e);
        }
      }
    };
  }, [saveState]);

  // 首屏是否存在有效快照，决定是否恢复。仅计算一次，避免恢复后被重复触发。
  const [hasSnapshot] = useState(() => {
    try {
      const raw = sessionStorage.getItem(storageKey);
      if (!raw) return false;
      const payload = deserialize(raw);
      if (!payload) return false;
      if (Date.now() - payload._savedAt > ttl) {
        sessionStorage.removeItem(storageKey);
        return false;
      }
      return true;
    } catch {
      return false;
    }
  });

  // 移除 POP 限制：只要存在有效（未过期）快照即恢复，浏览器返回(POP)与
  // 页面自定义返回按钮(PUSH)都能恢复用户离开时的确切状态。
  const shouldRestore = restoreOnBack && hasSnapshot && !isRestoringRef.current;

  useEffect(() => {
    if (shouldRestore) {
      isRestoringRef.current = true;
    } else {
      // 非恢复态时重置，确保下次返回（二次返回）仍能触发恢复。
      isRestoringRef.current = false;
    }
  }, [shouldRestore]);

  return {
    saveState,
    loadState,
    clearState,
    shouldRestore,
    isRestoring: isRestoringRef.current,
  };
}

export function useScrollPosition(options = {}) {
  // 允许注入滚动容器（如 AppShell 的主滚动区），默认使用 window 以向后兼容。
  const { getContainer = () => window } = options;
  const scrollRef = useRef(0);

  const getScrollY = useCallback(() => {
    const el = getContainer();
    if (!el) return 0;
    if (el === window) return window.scrollY || window.pageYOffset || 0;
    return el.scrollTop || 0;
  }, [getContainer]);

  const setScrollY = useCallback((y) => {
    const el = getContainer();
    if (!el) return;
    if (el === window) {
      window.scrollTo({ top: y, behavior: 'instant' });
    } else {
      el.scrollTop = y; // eslint-disable-line no-param-reassign
    }
  }, [getContainer]);

  const saveScroll = useCallback(() => {
    scrollRef.current = getScrollY();
  }, [getScrollY]);

  const restoreScroll = useCallback(() => {
    if (scrollRef.current > 0) {
      requestAnimationFrame(() => {
        setScrollY(scrollRef.current);
      });
    }
  }, [setScrollY]);

  const captureAndSave = useCallback(() => {
    scrollRef.current = getScrollY();
  }, [getScrollY]);

  return { saveScroll, restoreScroll, captureAndSave, scrollRef, getScrollY, setScrollY };
}
