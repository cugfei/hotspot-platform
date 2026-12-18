// 微信网站应用扫码登录面板
// - mock 模式：展示二维码 + 「模拟扫码」按钮（无需微信资质即可联调）
// - 真实模式：内嵌微信官方扫码 iframe，扫码后通过 postMessage 通知完成
import React, { useCallback, useEffect, useRef, useState } from 'react';
import { Button, Spin, Typography, Alert, Space } from 'antd';
import { QrcodeOutlined, ReloadOutlined } from '@ant-design/icons';
import { QRCodeSVG as QRCode } from 'qrcode.react';
import {
  prepareWechatQr,
  getWechatQrStatus,
  mockScanWechat,
  finalizeWechatLogin,
} from '../../services/wechatLogin';

const { Text, Paragraph } = Typography;

const STATUS_TEXT = {
  pending: '请使用微信扫描二维码',
  scanned: '扫码成功，正在登录…',
  authorized: '授权成功，正在登录…',
  expired: '二维码已失效，请点击刷新',
};

export default function WechatLoginPanel({ onSuccess, rememberMe = false }) {
  const [loading, setLoading] = useState(true);
  const [qr, setQr] = useState(null); // {ticket, mode, qr_url, qr_content}
  const [status, setStatus] = useState('pending');
  const [error, setError] = useState('');
  const [finalizing, setFinalizing] = useState(false);
  const [iframeLoaded, setIframeLoaded] = useState(false);

  const pollRef = useRef(null);
  const finalizedRef = useRef(false);
  const qrRef = useRef(null);

  const clearPoll = () => {
    if (pollRef.current) {
      clearInterval(pollRef.current);
      pollRef.current = null;
    }
  };

  const doFinalize = useCallback(
    async (ticket) => {
      if (finalizedRef.current) return;
      finalizedRef.current = true;
      clearPoll();
      setFinalizing(true);
    try {
      const res = await finalizeWechatLogin(ticket);
      if (res?.success) {
        onSuccess?.(res.token, res.user);
      } else {
        setError(res?.detail || '登录失败');
        setFinalizing(false);
        finalizedRef.current = false;
      }
    } catch (e) {
        setError(e?.response?.data?.detail || e?.message || '登录失败');
        setFinalizing(false);
        finalizedRef.current = false;
      }
    },
    [onSuccess]
  );

  const prepare = useCallback(async () => {
    setLoading(true);
    setError('');
    setFinalizing(false);
    finalizedRef.current = false;
    setIframeLoaded(false);
    setStatus('pending');
    try {
      const res = await prepareWechatQr(rememberMe);
      if (!res?.success) throw new Error(res?.detail || '获取二维码失败');
      const qrData = res.data;
      qrRef.current = qrData;
      setQr(qrData);
      setLoading(false);
      clearPoll();
      pollRef.current = setInterval(async () => {
        try {
          const st = await getWechatQrStatus(qrData.ticket);
          const s = st?.status || 'pending';
          setStatus(s);
          if (s === 'authorized') {
            doFinalize(qrData.ticket);
          } else if (s === 'expired') {
            clearPoll();
          }
        } catch {
          /* 轮询失败忽略，下次重试 */
        }
      }, 1500);
    } catch (e) {
      setError(e?.response?.data?.detail || e?.message || '获取二维码失败');
      setLoading(false);
    }
  }, [doFinalize]);

  useEffect(() => {
    prepare();
    // 真实模式：监听微信回跳页面的 postMessage
    const onMessage = (ev) => {
      try {
        const msg = ev.data || {};
        const ticket = qrRef.current?.ticket;
        if (msg?.type === 'wechat-login' && ticket) {
          setStatus('authorized');
          doFinalize(ticket);
        }
      } catch {
        /* ignore */
      }
    };
    window.addEventListener('message', onMessage);
    return () => {
      clearPoll();
      window.removeEventListener('message', onMessage);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const handleMockScan = async () => {
    if (!qr?.ticket) return;
    try {
      await mockScanWechat(qr.ticket);
      setStatus('scanned');
    } catch (e) {
      setError(e?.response?.data?.detail || e?.message || '模拟扫码失败');
    }
  };

  return (
    <div style={{ textAlign: 'center', padding: '8px 0' }}>
      {loading && <Spin tip="正在生成二维码…" />}

      {!loading && qr && (
        <>
          <div
            style={{
              width: qr.mode === 'wechat' ? 300 : 220,
              height: qr.mode === 'wechat' ? 400 : 220,
              margin: '0 auto 12px',
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'center',
              border: '1px solid #f0f0f0',
              borderRadius: 8,
              overflow: qr.mode === 'wechat' ? 'visible' : 'hidden',
              background: '#fff',
            }}
          >
            {qr.mode === 'wechat' ? (
              <iframe
                title="wechat-qr"
                src={qr.qr_url}
                onLoad={() => setIframeLoaded(true)}
                style={{
                  width: 300,
                  height: 400,
                  border: 'none',
                  display: iframeLoaded ? 'block' : 'none',
                }}
              />
            ) : (
              <QRCode value={qr.qr_content || qr.ticket} size={200} />
            )}
            {qr.mode === 'wechat' && !iframeLoaded && (
              <Spin tip="正在加载微信二维码…" />
            )}
          </div>

          {qr.mode === 'wechat' && status !== 'authorized' && (
            <Text type="secondary" style={{ fontSize: 12, display: 'block', marginBottom: 8 }}>
              真实微信扫码：请使用手机微信「扫一扫」扫描上方二维码
            </Text>
          )}

          <Paragraph type="secondary" style={{ marginBottom: 8 }}>
            {STATUS_TEXT[status] || STATUS_TEXT.pending}
          </Paragraph>

          {qr.mode === 'mock' && status !== 'authorized' && (
            <Space direction="vertical" style={{ width: '100%' }}>
              <Button
                type="primary"
                icon={<QrcodeOutlined />}
                onClick={handleMockScan}
                loading={status === 'scanned'}
              >
                模拟扫码登录（开发）
              </Button>
              <Text type="secondary" style={{ fontSize: 12 }}>
                Mock 模式：无需真实微信，点此按钮即可走完登录流程
              </Text>
            </Space>
          )}

          {status === 'expired' && (
            <Button icon={<ReloadOutlined />} onClick={prepare}>
              刷新二维码
            </Button>
          )}
        </>
      )}

      {error && (
        <Alert type="error" showIcon message={error} style={{ marginTop: 12 }} />
      )}

      {finalizing && <Spin tip="正在登录…" style={{ marginTop: 12 }} />}
    </div>
  );
}
