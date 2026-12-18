// src/services/aiAnalysis.js
/**
 * 热榜 HTML 报告服务 - API 调用封装
 *
 * 提供 TrendRadar 生成的 HTML 热榜报告的访问接口：
 * - 获取 HTML 报告文件列表（按日期分组）
 * - 获取单个 HTML 报告的完整内容
 */

import api from './api';

/**
 * 获取 HTML 报告列表（按日期分组，时间倒序）
 * @param {Object} params - 查询参数
 * @param {number} params.limit - 返回的文件数量上限 (默认 200)
 */
export const getHtmlReportList = (params = {}) => {
  const query = {
    limit: params.limit || 200,
  };
  return api.get('/ai-analysis/html-reports', { params: query });
};

/**
 * 获取单个 HTML 报告的内容 URL（供 iframe 直接加载）
 * @param {string} path - 报告路径，格式: "YYYY-MM-DD/HH-MM.html"
 */
export const getHtmlReportUrl = (path) => {
  return `/api/ai-analysis/html-reports/${path}`;
};

/**
 * 获取单个 HTML 报告的原始内容（文本形式）
 * @param {string} path - 报告路径，格式: "YYYY-MM-DD/HH-MM.html"
 */
export const getHtmlReportContent = (path) => {
  return api.get(`/ai-analysis/html-reports/${path}`, {
    responseType: 'text',
  });
};
