import { useCallback } from 'react';
import { useNavigate } from 'react-router-dom';
import { useReadingTabs } from '../contexts/ReadingTabsContext';

/**
 * 统一开文入口：登记/激活阅读标签后跳转到 /articles/:id。
 * 所有站内文章跳转（热榜、微信、RSS、助手推荐、文章内参考来源）统一复用，
 * 杜绝散落的 navigate('/articles/...') 造成标签遗漏。
 *
 * @param {{id:string, title?:string, platform?:string, sourceDate?:string}} param0
 *   id 为文章路由标识原始串（url_norm 或 wechat-/rss- 前缀 id），组件内统一 encodeURIComponent。
 */
export function useOpenArticle() {
  const { openTab } = useReadingTabs();
  const navigate = useNavigate();

  return useCallback(
    ({ id, title, platform, sourceDate }) => {
      if (!id) return;
      openTab({ id, title, platform, sourceDate });
      const seg = encodeURIComponent(id);
      const qs = sourceDate ? `?date=${encodeURIComponent(sourceDate)}` : '';
      navigate(`/articles/${seg}${qs}`);
    },
    [openTab, navigate]
  );
}
