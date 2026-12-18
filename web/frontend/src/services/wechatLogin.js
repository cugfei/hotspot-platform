// 微信扫码登录 API（与公众号文章管理 services/wechat.js 无关）
import api from './api';

// 申请扫码二维码
export const prepareWechatQr = (rememberMe = false) =>
  api.post('/wechat-login/qr/prepare', { remember_me: rememberMe });

// 轮询扫码状态
export const getWechatQrStatus = (ticket) =>
  api.get('/wechat-login/qr/status', { params: { ticket } });

// 模拟扫码（开发/演示，无需真实微信）
export const mockScanWechat = (ticket) =>
  api.post('/wechat-login/qr/mock-scan', null, { params: { ticket } });

// 票据授权后换取登录态
export const finalizeWechatLogin = (ticket) =>
  api.post('/wechat-login/qr/finalize', null, { params: { ticket } });

// 后台绑定/解绑微信
export const bindWechat = (payload) =>
  api.post('/wechat-login/admin/bind', payload);

export const unbindWechat = (username) =>
  api.post('/wechat-login/admin/unbind', { username });

// 后台扫码绑定：为指定平台用户生成扫码票据，并在扫码授权后确认绑定
export const prepareBindQr = (username) =>
  api.post('/wechat-login/qr/prepare-bind', { username });

export const finalizeBindQr = (ticket, role) =>
  api.post('/wechat-login/qr/finalize-bind', { ticket, role });
