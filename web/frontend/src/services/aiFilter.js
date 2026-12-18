/**
 * AI 筛选服务
 *
 * 封装热榜首页 AI 筛选所需的后端接口，镜像 keywords.js 的调用方式。
 * 后端统一返回 {success, data, message} 结构（api 拦截器已解包）。
 *
 * 多用户机制：兴趣描述按用户隔离（custom/ai/{username}_interests.txt），
 * 首次使用自动从通用模板 ai_interests_general.txt 初始化；超管可读写通用模板。
 */

import api from './api';

/**
 * 获取兴趣描述原文
 * @param {Object} [opts]
 * @param {string} [opts.scope='user'] - 'user' 个人文件 | 'general' 通用模板（仅超管）
 * @param {string} [opts.targetUsername] - 超管可指定他人用户名
 */
export function getInterests(opts = {}) {
  const { scope = 'user', targetUsername } = opts;
  return api.get('/ai-filter/interests', {
    params: { scope, target_username: targetUsername },
  });
}

/**
 * 保存兴趣描述
 * @param {string} content - 兴趣描述文本
 * @param {Object} [opts]
 * @param {string} [opts.scope='user'] - 'user' 个人文件 | 'general' 通用模板（仅超管）
 * @param {string} [opts.targetUsername] - 超管可指定他人用户名
 */
export function saveInterests(content, opts = {}) {
  const { scope = 'user', targetUsername } = opts;
  return api.put('/ai-filter/interests', { content, scope, target_username: targetUsername });
}

/**
 * 获取当前缓存的 AI 标签（含来源 hash 与提取时间）
 * @param {Object} [opts]
 * @param {string} [opts.username] - 指定用户；不传则后端按当前登录用户/超管模板决定
 */
export function getAITags(opts = {}) {
  const { username } = opts;
  return api.get('/ai-filter/tags', { params: { username } });
}

/**
 * 强制按当前兴趣重新提取标签（阶段 A）
 * @param {Object} [opts]
 * @param {string} [opts.scope='user'] - 'user' 个人文件 | 'general' 通用模板（仅超管）
 * @param {string} [opts.targetUsername] - 超管可指定他人用户名
 */
export function extractAITags(opts = {}) {
  const { scope = 'user', targetUsername } = opts;
  return api.post('/ai-filter/extract-tags', null, {
    params: { scope, target_username: targetUsername },
  });
}

/**
 * 对一批热榜标题做 AI 分类
 * @param {Array<{title: string, source: string}>} titles
 * @param {Object} [opts]
 * @param {string} [opts.interests] - 可选：前端临时覆盖兴趣描述
 * @param {string} [opts.username] - 可选：定位个人兴趣文件；不传则回退通用模板
 * @returns {Promise<{success: boolean, data: {tags, results, matched_count, unmatched_count}, message: string}>}
 */
export function classifyTitles(titles, opts = {}) {
  const { interests, username } = opts;
  // AI 分类可能耗时较长（热榜条数上涨到数百条后分批并发调用大模型，
  // 智谱免费版偶发偏慢），单独覆盖全局超时。后端整体兜底为 200s，这里对齐放宽，
  // 避免前端在 200s 前提前掐断导致「AI 筛选请求超时」。
  return api.post('/ai-filter/classify', { titles, interests, username }, { timeout: 200000 });
}

/**
 * 即时 AI 筛选：直接读取 Qdrant 预存的领域标签（ai_tag_ids）分组返回，不逐条调大模型（秒回）。
 * 与 classifyTitles 返回完全兼容的 {tags, results, matched_count, unmatched_count}，
 * 另附带 summaries（按索引映射的 AI 摘要）供卡片展示。
 * @param {Array<{title: string, source: string, url: string}>} items
 * @param {Object} [opts]
 */
export function domainFilter(items, opts = {}) {
  const { interests, username } = opts;
  // 即时路径通常秒回；但若后端无预存标签会回退 LLM 分类，故对齐放宽超时。
  return api.post('/ai-filter/domain-filter', { items, interests, username }, { timeout: 200000 });
}

/**
 * 后台预热 AI 分类结果（fire-and-forget）。
 * 热榜数据加载后调用，后端会在后台计算并写缓存，用户点击 AI 筛选时即可命中缓存秒回。
 * 失败时静默忽略，不影响主流程。
 * @param {Array<{title: string, source: string}>} titles
 * @param {Object} [opts]
 * @param {string} [opts.interests] - 可选：前端临时覆盖兴趣描述
 * @param {string} [opts.username] - 可选：定位个人兴趣文件；不传则回退通用模板
 */
export function warmupAIFilter(titles, opts = {}) {
  const { interests, username } = opts;
  return api
    .post('/ai-filter/warmup', { titles, interests, username })
    .catch((err) => {
      // 预热失败不应打扰用户（如未配置 API Key、兴趣为空等），仅记录。
      if (process.env.NODE_ENV !== 'production') {
        console.warn('[AI筛选] 后台预热未成功（已忽略）:', err?.message || err);
      }
    });
}
