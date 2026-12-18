// src/services/wechat.js
import api from './api';

// 微信图床域名（与后端 /wechat/proxy-image 白名单保持一致）
const WECHAT_IMG_HOSTS = [
  'mmbiz.qpic.cn',
  'mmbiz.qlogo.cn',
  'wx.qlogo.cn',
  'mmecoa.qpic.cn',
  'mp.weixin.qq.com',
  'weixin.qq.com',
];

/**
 * 公众号头像 URL 处理：微信头像多为图床外链（mmbiz.qpic.cn / wx.qlogo.cn 等），
 * 浏览器直接 <img> 会被微信 referer 防盗链拦截。这里仅对微信图床域名走
 * /api/wechat/proxy-image 代理，本地路径（/static/...）、data: URI 及非微信
 * 源（如 Mock 的 via.placeholder.com）直接透传，避免代理白名单拒绝。
 */
export const wechatAvatarUrl = (url) => {
  if (!url) return '';
  if (url.startsWith('/') || url.startsWith('data:')) return url;
  try {
    const host = new URL(url).hostname.toLowerCase();
    if (WECHAT_IMG_HOSTS.some((h) => host === h || host.endsWith(`.${h}`))) {
      return `/api/wechat/proxy-image?url=${encodeURIComponent(url)}`;
    }
  } catch {
    return url;
  }
  return url;
};

// 获取微信公众号列表
export const getWechatMps = (params = {}) => {
  return api.get('/wechat/mps', { params });
};

// 搜索微信公众号
export const searchWechatMps = (kw, params = {}) => {
  return api.get(`/wechat/mps/search/${kw}`, { params });
};

// 获取单个公众号详情
export const getWechatMp = (mpId) => {
  return api.get(`/wechat/mps/${mpId}`);
};

// 获取微信文章列表
export const getWechatArticles = (params = {}) => {
  return api.get('/wechat/articles', { params });
};

// 获取微信文章详情
export const getWechatArticle = (articleId, includeContent = false) => {
  return api.get(`/wechat/articles/${articleId}`, {
    params: { include_content: includeContent }
  });
};

// 标记文章为已读
export const markWechatArticleRead = (articleId, isRead = true) => {
  return api.put(`/wechat/articles/${articleId}/read`, {}, {
    params: { is_read: isRead }
  });
};

// 收藏/取消收藏文章
export const markWechatArticleFavorite = (articleId, isFavorite = true) => {
  return api.put(`/wechat/articles/${articleId}/favorite`, {}, {
    params: { is_favorite: isFavorite }
  });
};

// 刷新文章
export const refreshWechatArticle = (articleId) => {
  return api.post(`/wechat/articles/${articleId}/refresh`);
};

// 获取刷新任务状态
export const getWechatRefreshTask = (taskId) => {
  return api.get(`/wechat/articles/refresh/tasks/${taskId}`);
};

// 获取服务状态
export const getWechatStatus = () => {
  return api.get('/wechat/status');
};

// 抓取微信文章正文并返回 Markdown
// 后端会阻塞等待 we-mp-rss 抓取完成（最长约 120 秒），故放宽超时时间
export const fetchWechatArticleContent = (articleId) => {
  return api.post(
    `/wechat/articles/${articleId}/fetch-content`,
    {},
    { timeout: 180000 }
  );
};

// 获取微信文章详情（热点平台文章详情页专用，返回含 Markdown 正文的数据）
export const getWechatArticleDetail = (articleId) => {
  return api.get(`/wechat/articles/${articleId}/detail`);
};

// 获取微信文章的 AI 分析结果（缓存）
export const getWechatArticleAnalysis = (articleId, params = {}) => {
  const queryParams = new URLSearchParams(params).toString();
  const queryString = queryParams ? `?${queryParams}` : '';
  return api.get(`/wechat/articles/${encodeURIComponent(articleId)}/analysis${queryString}`);
};

// 触发微信文章 AI 分析（生成 / 重新生成）
export const analyzeWechatArticle = (articleId, params = {}, body = {}) => {
  const queryParams = new URLSearchParams(params).toString();
  const queryString = queryParams ? `?${queryParams}` : '';
  return api.post(`/wechat/articles/${encodeURIComponent(articleId)}/analysis${queryString}`, body);
};

// ============== 精选文章（手动添加单篇文章，不订阅整个公众号） ==============
// 系统公众号 ID：we-mp-rss 用它把手动导入的文章归到「精选文章」分类
export const FEATURED_MP_ID = 'MP_WXS_FEATURED_ARTICLES';
export const FEATURED_MP_NAME = '精选文章';

// 列出已添加的精选文章（复用 getWechatArticles，传入 mp_id 过滤）
export const listWechatFeaturedArticles = (params = {}) => {
  return getWechatArticles({ mp_id: FEATURED_MP_ID, ...params });
};

// 添加一篇精选文章（返回 task_id；前端再轮询 getWechatFeaturedArticleTask 拿到最终结果）
export const addWechatFeaturedArticle = (url) => {
  return api.post('/wechat/featured/article', { url });
};

// 查询精选文章添加任务状态
export const getWechatFeaturedArticleTask = (taskId) => {
  return api.get(`/wechat/featured/article/tasks/${encodeURIComponent(taskId)}`);
};

// 获取公众号文章统计（总数 / 有正文数 / 无正文数 / 基本信息）
export const getWechatMpStats = (mpId) => {
  return api.get(`/wechat/mps/${encodeURIComponent(mpId)}/stats`);
};

// 触发指定公众号的正文补抓任务
export const syncMpContent = (mpId) => {
  return api.post(`/wechat/mps/${encodeURIComponent(mpId)}/sync-content`);
};
