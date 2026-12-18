/**
 * 登录/注册弹窗（增强版）。替代 antd Modal/Form/Tabs/QRCode/Progress/message，
 * 改用 MUI Dialog + Tabs + TextField + LinearProgress + useToast。
 * 三个 Tab：密码登录 / 注册账号 / 扫码（占位）。保留 props 契约。
 */
import { useState } from 'react';
import {
  Box,
  Button,
  Checkbox,
  Dialog,
  DialogContent,
  Divider,
  FormControlLabel,
  IconButton,
  LinearProgress,
  Link as MuiLink,
  Stack,
  Tab,
  Tabs,
  TextField,
  Typography,
} from '@mui/material';
import CloseIcon from '@mui/icons-material/Close';
import { LockOutlined, MailOutlined, QrcodeOutlined, SafetyCertificateOutlined, UserOutlined, WechatOutlined } from '@mui/icons-material';
import { useAuth } from '../../contexts/AuthContext';
import { useToast } from '../feedback/ToastProvider';

const calcPasswordStrength = (pwd) => {
  if (!pwd) return { score: 0, label: '', color: '#d9d9d9', percent: 0 };
  let score = 0;
  if (pwd.length >= 8) score++;
  if (/[a-z]/.test(pwd)) score++;
  if (/[A-Z]/.test(pwd)) score++;
  if (/\d/.test(pwd)) score++;
  if (/[^a-zA-Z0-9]/.test(pwd)) score++;
  const labels = ['', '弱', '较弱', '中等', '强', '非常强'];
  const colors = ['#ff4d4f', '#ff7875', '#ffc53d', '#73d13d', '#389e0d', '#389e0d'];
  return { score, label: labels[score], color: colors[score], percent: (score / 5) * 100 };
};

export default function LoginModal({ open, onClose, onSuccess }) {
  const { login: authLogin, register } = useAuth();
  const toast = useToast();

  const [activeTab, setActiveTab] = useState('login');
  const [loading, setLoading] = useState(false);

  const [login, setLogin] = useState({ username: '', password: '' });
  const [registerForm, setRegisterForm] = useState({
    username: '',
    password: '',
    confirm: '',
    email: '',
    nickname: '',
  });
  const [rememberMe, setRememberMe] = useState(() => localStorage.getItem('trendradar_remember') === 'true');
  const [passwordStrength, setPasswordStrength] = useState({ score: 0, label: '', color: '#d9d9d9', percent: 0 });

  const handleLogin = async () => {
    if (!login.username || !login.password) {
      toast.error('请输入用户名和密码');
      return;
    }
    setLoading(true);
    try {
      const result = await authLogin({ username: login.username, password: login.password, rememberMe });
      if (result.success) {
        setLogin({ username: '', password: '' });
        onSuccess?.(result.user);
        onClose?.();
      }
    } catch (err) {
      toast.error(err.response?.data?.detail || err.message || '登录失败');
    } finally {
      setLoading(false);
    }
  };

  const handleRegister = async () => {
    const { username, password, confirm, email, nickname } = registerForm;
    if (!username) return toast.error('请输入用户名');
    if (!/^[a-zA-Z0-9_\u4e00-\u9fff]+$/.test(username)) return toast.error('用户名仅支持字母、数字、下划线和中文');
    if (!password || password.length < 8) return toast.error('密码至少 8 位');
    if (!/^(?=.*[a-z])(?=.*[A-Z])(?=.*\d)(?=.*[^a-zA-Z0-9])/.test(password))
      return toast.error('密码需包含大小写字母、数字和特殊字符');
    if (password !== confirm) return toast.error('两次输入的密码不一致');

    setLoading(true);
    try {
      const result = await register({
        username,
        password,
        confirm_password: confirm,
        email: email || undefined,
        nickname: nickname || undefined,
      });
      if (result.success) {
        toast.success(`注册成功！欢迎 ${result.username}`);
        setRegisterForm({ username: '', password: '', confirm: '', email: '', nickname: '' });
        setActiveTab('login');
        setLogin((s) => ({ ...s, username: result.username }));
      }
    } catch (err) {
      toast.error(err.response?.data?.detail || err.message || '注册失败');
    } finally {
      setLoading(false);
    }
  };

  const renderPasswordStrength = () =>
    !passwordStrength.label ? null : (
      <Box sx={{ mt: 1 }}>
        <LinearProgress
          variant="determinate"
          value={passwordStrength.percent}
          sx={{ height: 4, borderRadius: '999px', bgcolor: 'divider', '& .MuiLinearProgress-bar': { bgcolor: passwordStrength.color } }}
        />
        <Typography variant="caption" color="text.secondary">
          密码强度：<Box component="span" sx={{ color: passwordStrength.color, fontWeight: 600 }}>{passwordStrength.label}</Box>
        </Typography>
      </Box>
    );

  const renderLoginForm = () => (
    <Stack spacing={2} component="form" onSubmit={(e) => { e.preventDefault(); handleLogin(); }}>
      <TextField
        label="用户名"
        value={login.username}
        onChange={(e) => setLogin((s) => ({ ...s, username: e.target.value }))}
        InputProps={{ startAdornment: <UserOutlined style={{ marginRight: 8, color: '#8A938B' }} /> }}
        autoFocus
        fullWidth
      />
      <TextField
        label="密码"
        type="password"
        value={login.password}
        onChange={(e) => setLogin((s) => ({ ...s, password: e.target.value }))}
        InputProps={{ startAdornment: <LockOutlined style={{ marginRight: 8, color: '#8A938B' }} /> }}
        fullWidth
      />
      <FormControlLabel
        control={<Checkbox checked={rememberMe} onChange={(e) => setRememberMe(e.target.checked)} />}
        label="记住我"
      />
      <Button type="submit" variant="contained" loading={loading} fullWidth sx={{ height: 44, borderRadius: 2 }}>
        登 录
      </Button>
    </Stack>
  );

  const renderRegisterForm = () => (
    <Stack spacing={2}>
      <TextField label="用户名" placeholder="用户名（3-20位字母数字下划线）" value={registerForm.username}
        onChange={(e) => setRegisterForm((s) => ({ ...s, username: e.target.value }))}
        InputProps={{ startAdornment: <UserOutlined style={{ marginRight: 8, color: '#8A938B' }} /> }} fullWidth />
      <TextField label="密码" type="password" placeholder="密码（8位+大小写+数字+特殊字符）" value={registerForm.password}
        onChange={(e) => { setRegisterForm((s) => ({ ...s, password: e.target.value })); setPasswordStrength(calcPasswordStrength(e.target.value)); }}
        InputProps={{ startAdornment: <LockOutlined style={{ marginRight: 8, color: '#8A938B' }} /> }} fullWidth />
      {renderPasswordStrength()}
      <TextField label="确认密码" type="password" value={registerForm.confirm}
        onChange={(e) => setRegisterForm((s) => ({ ...s, confirm: e.target.value }))}
        InputProps={{ startAdornment: <SafetyCertificateOutlined style={{ marginRight: 8, color: '#8A938B' }} /> }} fullWidth />
      <TextField label="邮箱（选填）" value={registerForm.email}
        onChange={(e) => setRegisterForm((s) => ({ ...s, email: e.target.value }))}
        InputProps={{ startAdornment: <MailOutlined style={{ marginRight: 8, color: '#8A938B' }} /> }} fullWidth />
      <TextField label="昵称（选填）" value={registerForm.nickname}
        onChange={(e) => setRegisterForm((s) => ({ ...s, nickname: e.target.value }))}
        InputProps={{ startAdornment: <UserOutlined style={{ marginRight: 8, color: '#8A938B' }} /> }} fullWidth />
      <Button variant="contained" onClick={handleRegister} loading={loading} fullWidth sx={{ height: 44, borderRadius: 2 }}>
        注 册
      </Button>
    </Stack>
  );

  const renderQrCode = () => (
    <Box sx={{ textAlign: 'center', py: 3 }}>
      <Box sx={{ width: 180, height: 180, mx: 'auto', mb: 2, borderRadius: 3, border: '1px dashed', borderColor: 'divider', display: 'grid', placeItems: 'center', color: 'text.secondary' }}>
        <QrcodeOutlined style={{ fontSize: 48 }} />
      </Box>
      <Typography variant="body2" color="text.secondary">微信扫码登录（即将上线）</Typography>
      <Button onClick={() => { setActiveTab('login'); setPasswordStrength({ score: 0, label: '', color: '#d9d9d9', percent: 0 }); }} sx={{ mt: 1 }}>
        切换到密码登录
      </Button>
    </Box>
  );

  return (
    <Dialog open={open} onClose={onClose} maxWidth="xs" fullWidth disableEscapeKeyDown={loading}>
      <IconButton onClick={onClose} disabled={loading} aria-label="关闭" sx={{ position: 'absolute', right: 8, top: 8, zIndex: 1 }}>
        <CloseIcon />
      </IconButton>
      <DialogContent sx={{ px: { xs: 3, sm: 4 }, pt: 4, pb: 2 }}>
        <Box sx={{ textAlign: 'center', mb: 2 }}>
          <Box sx={{ width: 56, height: 56, borderRadius: '16px', background: 'linear-gradient(135deg, #C8102E 0%, #D6453E 100%)', display: 'inline-flex', alignItems: 'center', justifyContent: 'center', mb: 1.5 }}>
            <UserOutlined style={{ color: '#fff', fontSize: 28 }} />
          </Box>
          <Typography variant="h4" sx={{ fontFamily: "'Noto Serif SC', serif", mb: 0.5 }}>
            {activeTab === 'register' ? '创建账号' : '欢迎回来'}
          </Typography>
          <Typography variant="body2" color="text.secondary">
            {activeTab === 'register' ? '加入 山西广播电视台 热点发现平台' : '登录以继续使用平台功能'}
          </Typography>
        </Box>

        <Tabs value={activeTab} onChange={(_, v) => { setActiveTab(v); setPasswordStrength({ score: 0, label: '', color: '#d9d9d9', percent: 0 }); }} centered>
          <Tab icon={<LockOutlined />} iconPosition="start" label="登录" value="login" />
          <Tab icon={<UserOutlined />} iconPosition="start" label="注册" value="register" />
          <Tab icon={<QrcodeOutlined />} iconPosition="start" label="扫码" value="qrcode" />
        </Tabs>

        <Box sx={{ mt: 2 }}>
          {activeTab === 'login' && renderLoginForm()}
          {activeTab === 'register' && renderRegisterForm()}
          {activeTab === 'qrcode' && renderQrCode()}
        </Box>

        {activeTab !== 'register' && (
          <>
            <Divider sx={{ my: 1.5 }}>其他方式</Divider>
            <Stack direction="row" justifyContent="center" spacing={2}>
              <IconButton onClick={() => toast.info('微信扫码登录开发中...')} aria-label="微信扫码登录">
                <WechatOutlined style={{ color: '#07C160', fontSize: 22 }} />
              </IconButton>
            </Stack>
          </>
        )}
      </DialogContent>
    </Dialog>
  );
}
