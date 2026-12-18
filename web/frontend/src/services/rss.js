// RSS 内容浏览相关接口（后端路由已挂载在 /api 下）
import api from './api';

// 订阅源列表
export const getRssFeeds = (params = {}) => api.get('/rss/feeds', { params });

// 某订阅源下的文章列表
export const getRssFeedArticles = (feedId, params = {}) =>
  api.get(`/rss/feeds/${feedId}/articles`, { params });

// 按 id 获取单篇文章（含正文）
export const getRssArticleDetail = (articleId) =>
  api.get(`/rss/articles/${articleId}`);

// 触发全局 RSS 同步（用于重新抓取正文）
export const triggerRssSync = () => api.post('/rss/trigger');
