import http from './http'
import axios from 'axios'
import { Message } from '@arco-design/web-vue'
export interface LoginParams {
  username: string
  password: string
}

export interface LoginResult {
  access_token: string
  token_type: string
}

export const login = (data: LoginParams) => {
  const formData = new URLSearchParams()
  formData.append('username', data.username)
  formData.append('password', data.password)
  return http.post<LoginResult>('/wx/auth/login', formData, {
    headers: {
      'Content-Type': 'application/x-www-form-urlencoded'
    }
  })
}

export interface VerifyResult {
  is_valid: boolean
  username: string
  expires_at?: number
}

export const verifyToken = () => {
  return http.get<VerifyResult>('/wx/auth/verify')
}
let qrCodeIntervalId:number = 0;
let qrCodeCounter = 0;

export const QRCode = () => {
  return new Promise((resolve, reject) => {
    if (qrCodeIntervalId) {
      clearInterval(qrCodeIntervalId);
      qrCodeIntervalId = 0;
    }
    qrCodeCounter = 0;

    http.get('/wx/auth/qr/code').then(res => {
      // 后端已等待二维码生成，若 is_exists 为 true 可直接返回
      if (res?.is_exists) {
        resolve(res);
        return;
      }
      const maxAttempts = 60; // 最多等待 60 秒
      qrCodeIntervalId = window.setInterval(() => {
        qrCodeCounter++;
        if(qrCodeCounter > maxAttempts) {
          clearInterval(qrCodeIntervalId);
          qrCodeIntervalId = 0;
          reject(new Error('获取二维码超时'));
          return;
        }
        // 使用 http 客户端以携带 Authorization 与 baseURL，避免 CORS/鉴权问题
        http.head(res?.code).then(response => {
          if(response.status === 200){
            clearInterval(qrCodeIntervalId);
            qrCodeIntervalId = 0;
            resolve(res)
          }
        }).catch(err => {
          if(qrCodeCounter >= maxAttempts) {
            clearInterval(qrCodeIntervalId);
            qrCodeIntervalId = 0;
            reject(err);
          }
        })
      }, 1000)
    }).catch(reject)
  })
}
let interval_status_Id:number=0
export const stopQRCodeStatusPolling = () => {
  if (interval_status_Id) {
    clearInterval(interval_status_Id);
    interval_status_Id = 0;
  }
}
export const checkQRCodeStatus = (onStatus?: (status: string) => void) => {
  return new Promise((resolve, reject) => {
    stopQRCodeStatusPolling();
    let attempts = 0;
    let lastNotified = '';
    const maxAttempts = 120; // 最多轮询 6 分钟
    interval_status_Id = window.setInterval(() => {
      attempts++;
      if (attempts > maxAttempts) {
        stopQRCodeStatusPolling();
        reject(new Error('授权状态检查超时'));
        return;
      }
      http.get("wx/auth/qr/status").then(response => {
        // 兼容 http 拦截器返回 data 或原始 axios response
        const data = response?.data ?? response;
        const status = data?.status;
        if (status && status !== lastNotified) {
          lastNotified = status;
          if (onStatus) onStatus(status);
        }
        // 优先级：成功 > 已扫描(继续轮询) > 失败 > 过期 > 等待(继续轮询)
        if (data?.login_status || status === 'success') {
          Message.success('授权成功');
          stopQRCodeStatusPolling();
          resolve(response);
          return;
        }
        if (status === 'scanned') {
          // 已扫描待确认，继续轮询，不报错（由 onStatus 提示用户）
          return;
        }
        if (status === 'failed') {
          Message.error('授权失败，请重试');
          stopQRCodeStatusPolling();
          reject(new Error('授权失败'));
          return;
        }
        if (status === 'expired') {
          Message.error('二维码已失效，请重新获取');
          stopQRCodeStatusPolling();
          reject(new Error('二维码已失效'));
          return;
        }
        // 兜底：仅当登录未成功且二维码确实缺失、且非等待/已扫描中间态时，才判失效，
        // 杜绝"重新获取瞬间删文件"或"登录处理中"造成的误报
        if (data?.qr_code === false && status !== 'waiting' && status !== 'scanned') {
          Message.error('二维码已失效，请重新获取');
          stopQRCodeStatusPolling();
          reject(new Error('二维码已失效'));
          return;
        }
      }).catch(err => {
        // 继续轮询，由 maxAttempts 控制总超时
        console.error('检查授权状态失败:', err);
      });
    }, 3000);
  });
}
export const refreshToken = () => {
  return http.post<LoginResult>('/wx/auth/refresh')
}

export const logout = () => {
  return http.post('/wx/auth/logout')
}

export const getCurrentUser = () => {
  return http.get('/wx/user')
}

// ===== 密码找回相关 =====

export interface RequestResetCodeParams {
  username: string
}

export interface ResetPasswordParams {
  username: string
  code: string
  new_password: string
}

export const requestResetCode = (data: RequestResetCodeParams) => {
  return http.post('/wx/auth/password/reset-request', data)
}

export const resetPassword = (data: ResetPasswordParams) => {
  return http.post('/wx/auth/password/reset', data)
}