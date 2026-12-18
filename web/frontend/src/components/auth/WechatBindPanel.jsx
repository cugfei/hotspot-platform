// 后台「扫码绑定微信」面板（挂在用户管理弹窗内）
// - mock 模式：展示二维码 + 「模拟扫码」按钮（无需微信资质即可联调）
// - 真实模式：内嵌微信官方扫码 iframe，扫码授权后由管理员确认绑定
// 复用现有扫码票据机制：prepare-bind 生成绑定专用票据，扫码授权后由 finalize-bind 确认。
import React, { useCallback, useEffect, useRef, useState } from 'react';
import {
  Alert,
  Button,
  Select,
  Space,
  Spin,
  Tag,
  Typography,
} from 'antd';
import { QrcodeOutlined, ReloadOutlined } from '@ant-design/icons';
import { QRCodeSVG as QRCode } from 'qrcode.react';
import {
  prepareBindQr,
  getWechatQrStatus,
  mockScanWechat,
  finalizeBindQr,
} from '../../services/wechatLogin';

const { Text, Paragraph } = Typography;

const STATUS_TEXT = {
  pending: '请使用微信扫描二维码',
  scanned: '扫码成功，等待确认…',
  authorized: '授权成功，请确认绑定',
  expired: '二维码已失效，请点击刷新',
};

export default function WechatBindPanel({ username, defaultRole = 'user', onSuccess }) {
  const [loading, setLoading] = useState(true);
  const [qr, setQr] = useState(null); // {ticket, mode, qr_url, qr_content}
  const [status, setStatus] = useState('pending');
  const [scanned, setScanned] = useState(null); // {openid, nickname}
  const [role, setRole] = useState(defaultRole);
  const [error, setError] = useState('');
  const [submitting, setSubmitting] = useState(false);

  const pollRef = useRef(null);
  const confirmedRef = useRef(false);

  const clearPoll = () => {
    if (pollRef.current) {
      clearInterval(pollRef.current);
      pollRef.current = null;
    }
  };

  const prepare = useCallback(async () => {
    setLoading(true);
    setError('');
    setSubmitting(false);
    confirmedRef.current = false;
    setStatus('pending');
    setScanned(null);
    try {
      const res = await prepareBindQr(username);
      if (!res?.success) throw new Error(res?.detail || '获取二维码失败');
      const qrData = res.data;
      setQr(qrData);
      setLoading(false);
      clearPoll();
      pollRef.current = setInterval(async () => {
        try {
          const st = await getWechatQrStatus(qrData.ticket);
          const s = st?.status || 'pending';
          setStatus(s);
          if (s === 'authorized') {
            setScanned({ openid: st?.openid, nickname: st?.nickname });
            clearPoll();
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
  }, [username]);

  useEffect(() => {
    prepare();
    return () => clearPoll();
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

  const handleConfirm = async () => {
    if (!qr?.ticket || confirmedRef.current) return;
    confirmedRef.current = true;
    setSubmitting(true);
    setError('');
    try {
      const res = await finalizeBindQr(qr.ticket, role);
      if (res?.success) {
        onSuccess?.(res.data, role);
      } else {
        setError(res?.detail || '绑定失败');
        setSubmitting(false);
        confirmedRef.current = false;
      }
    } catch (e) {
      setError(e?.response?.data?.detail || e?.message || '绑定失败');
      setSubmitting(false);
      confirmedRef.current = false;
    }
  };

  return (
    <div style={{ textAlign: 'center', padding: '8px 0' }}>
      {loading && <Spin tip="正在生成二维码…" />}

      {!loading && qr && (
        <>
          <div
            style={{
              width: 220,
              height: 220,
              margin: '0 auto 12px',
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'center',
              border: '1px solid #f0f0f0',
              borderRadius: 8,
              overflow: 'hidden',
            }}
          >
            {qr.mode === 'wechat' ? (
              <iframe
                title="wechat-qr"
                src={qr.qr_url}
                style={{ width: 300, height: 400, border: 'none' }}
              />
            ) : (
              <QRCode value={qr.qr_content || qr.ticket} size={200} />
            )}
          </div>

          <Paragraph type="secondary" style={{ marginBottom: 8 }}>
            {STATUS_TEXT[status] || STATUS_TEXT.pending}
          </Paragraph>

          {status === 'authorized' && scanned && (
            <div style={{ marginBottom: 12 }}>
              <Tag color="green">已扫码</Tag>
              <Text>{scanned.nickname || '微信用户'}</Text>
              <br />
              <Text type="secondary" style={{ fontSize: 12 }}>
                openid: {scanned.openid}
              </Text>
            </div>
          )}

          {qr.mode === 'mock' && status !== 'authorized' && (
            <Space direction="vertical" style={{ width: '100%' }}>
              <Button
                type="primary"
                icon={<QrcodeOutlined />}
                onClick={handleMockScan}
                loading={status === 'scanned'}
              >
                模拟扫码（开发）
              </Button>
              <Text type="secondary" style={{ fontSize: 12 }}>
                Mock 模式：点此按钮即可走完扫码流程，无需真实微信
              </Text>
            </Space>
          )}

          {status === 'authorized' && (
            <Space direction="vertical" style={{ width: '100%' }}>
              <div style={{ textAlign: 'left' }}>
                <Text type="secondary">绑定角色：</Text>
                <Select
                  value={role}
                  onChange={setRole}
                  style={{ width: '100%', marginTop: 6 }}
                  options={[
                    { value: 'user', label: '普通用户 (user)' },
                    { value: 'super_admin', label: '超级管理员 (super_admin)' },
                  ]}
                />
              </div>
              <Button
                type="primary"
                block
                loading={submitting}
                onClick={handleConfirm}
              >
                确认绑定到「{username}」
              </Button>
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

      {submitting && <Spin tip="正在绑定…" style={{ marginTop: 12 }} />}
    </div>
  );
}
