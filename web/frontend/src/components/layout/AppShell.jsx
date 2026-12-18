/**
 * 全局应用壳层（森系编辑风）。替代 antd Layout/Menu/Drawer/Dropdown/Avatar，
 * 改用 MUI AppBar + Drawer(permanent 桌面 / temporary 移动) + List 导航 + Menu 用户菜单。
 * 保留 skip-link、移动端 Drawer、wideLayout 切换与管理员可见项过滤。
 */
import { useEffect, useRef, useState } from 'react';
import {
  AppBar,
  Avatar,
  Box,
  Button,
  CircularProgress,
  Divider,
  Drawer,
  IconButton,
  List,
  ListItemButton,
  ListItemIcon,
  ListItemText,
  Menu,
  MenuItem,
  Toolbar,
  useTheme,
} from '@mui/material';
import MenuIcon from '@mui/icons-material/Menu';
import {
  BarChart3,
  Bell,
  Bookmark,
  ChevronDown,
  Database,
  FileText,
  Flame,
  Lightbulb,
  LogOut,
  MessageSquare,
  MessagesSquare,
  Radar,
  Rss,
  Search,
  Settings,
  ShieldCheck,
  UserCircle,
  ArrowUp,
} from 'lucide-react';
import { Outlet, useLocation, useNavigate } from 'react-router-dom';
import { usePreferences } from '../../contexts/PreferencesContext';
import { useAuth } from '../../contexts/AuthContext';
import { ReadingTabsProvider } from '../../contexts/ReadingTabsContext';
import ReadingTabBar from './ReadingTabBar';
import MaxKBEmbed from '../MaxKBEmbed';
import { layout } from '../../theme/tokens';
import logoStation from '../../assets/2.png';   // 山西广播电视台 logo（带中英文）
import lightPillar from '../../assets/1.png';  // 红色光柱图（装饰图）

const NAV_ITEMS = [
  // ===== 内容 =====
  { key: '/', icon: Flame, label: '热榜总览' },
  { key: '/assistant', icon: MessagesSquare, label: '智能助手' },
  { key: '/ai-analysis', icon: BarChart3, label: '热榜分析报告' },
  { key: '/wechat', icon: MessageSquare, label: '微信公众号' },
  { key: '/materials', icon: Bookmark, label: '素材中心' },
  { key: '/rss-content', icon: Rss, label: 'RSS 内容' },
  { type: 'divider' },
  // ===== 配置设置 =====
  { key: '/sources', icon: Radar, label: '采集源配置', adminOnly: true },
  { key: '/keywords', icon: Search, label: '关键词配置', adminOnly: true },
  { key: '/content', icon: FileText, label: '内容策略', adminOnly: true },
  { key: '/ai-config', icon: Lightbulb, label: 'AI 大模型配置', adminOnly: true },
  { key: '/agent-config', icon: Lightbulb, label: '智能体配置', adminOnly: true },
  { key: '/wechat-manage', icon: MessageSquare, label: '公众号管理', adminOnly: true },
  { key: '/rss-admin', icon: Rss, label: 'RSS 订阅管理', adminOnly: true },
  { type: 'divider' },
  // ===== 管理 =====
  { key: '/notify', icon: Bell, label: '通知管理', adminOnly: true },
  { key: '/users', icon: UserCircle, label: '用户管理', adminOnly: true },
  { key: '/settings', icon: Settings, label: '系统设置', adminOnly: true },
  { key: '/profile', icon: UserCircle, label: '个人中心' },
];

export default function AppShell() {
  const theme = useTheme();
  const isDark = theme.palette.mode === 'dark';
  const navigate = useNavigate();
  const location = useLocation();
  const { wideLayout } = usePreferences();
  const [mobileOpen, setMobileOpen] = useState(false);
  const [isMobile, setIsMobile] = useState(false);
  const [isAdmin, setIsAdmin] = useState(false);
  const [anchorEl, setAnchorEl] = useState(null);
  // 回到顶部：引用主滚动容器，监听其滚动以控制悬浮按钮显隐
  const mainScrollRef = useRef(null);
  // 记录真正发生滚动的元素（可能是内部子容器，而非主容器 Box 本身）
  const lastScrollElRef = useRef(null);
  const [showBackTop, setShowBackTop] = useState(false);

  // 用原生 capture 监听，确保捕获任意后代滚动容器的 scroll 事件
  // （React 合成 onScroll 在内部子容器滚动、currentTarget 指向 Box 时 scrollTop 恒为 0，会判定失效）。
  useEffect(() => {
    const box = mainScrollRef.current;
    if (!box) return undefined;
    const onScroll = (e) => {
      const target =
        e && e.target && e.target.scrollTop != null && e.target.scrollTop > 0
          ? e.target
          : box;
      lastScrollElRef.current = target;
      // 离开页面顶部即显示返回顶部按钮（原阈值 200px 会让按钮出现得太迟，
      // 给用户“按钮消失”的错觉）；滚回顶部时自动隐藏。
      setShowBackTop(target.scrollTop > 0);
    };
    box.addEventListener('scroll', onScroll, true);
    window.addEventListener('scroll', onScroll, true);
    return () => {
      box.removeEventListener('scroll', onScroll, true);
      window.removeEventListener('scroll', onScroll, true);
    };
  }, []);

  const scrollToTop = () => {
    // 优先滚真实滚动元素，回退滚主容器 Box
    const el = lastScrollElRef.current || mainScrollRef.current;
    el?.scrollTo({ top: 0, behavior: 'smooth' });
  };

  const { user, isAuthenticated, isLoading: authLoading, logout, isAdmin: isSuperAdmin } = useAuth();

  useEffect(() => {
    const mq = window.matchMedia('(max-width: 767px)');
    const update = () => setIsMobile(mq.matches);
    update();
    mq.addEventListener('change', update);
    return () => mq.removeEventListener('change', update);
  }, []);

  useEffect(() => {
    setIsAdmin(isSuperAdmin);
  }, [isSuperAdmin]);

  const selectedKey =
    location.pathname === '/' || location.pathname.startsWith('/hotspots')
      ? '/'
      : location.pathname.startsWith('/assistant')
        ? '/assistant'
        : location.pathname.startsWith('/ai-analysis')
          ? '/ai-analysis'
        : location.pathname === '/wechat'
          ? '/wechat'
            : location.pathname.startsWith('/materials')
              ? '/materials'
              : location.pathname.startsWith('/users')
                ? '/users'
                : location.pathname;

  // 先按管理员权限过滤，再压缩多余（相邻或首尾）分隔线，避免非管理员下空分组出现连续分隔线。
  const filteredNav = NAV_ITEMS.filter((item) => (item.adminOnly ? isAdmin : true));
  const navItems = filteredNav.filter((item, i) => {
    if (item.type !== 'divider') return true;
    const prev = filteredNav[i - 1];
    const next = filteredNav[i + 1];
    const prevDivider = !prev || prev.type === 'divider';
    const nextDivider = !next || next.type === 'divider';
    return !(prevDivider || nextDivider);
  });

  const renderNavList = (onItemClick) => (
    <Box sx={{ overflowY: 'auto', py: 1, height: '100%' }}>
      <List disablePadding>
        {navItems.map((item, idx) =>
          item.type === 'divider' ? (
            <Divider key={`d-${idx}`} sx={{ my: 1, mx: 2 }} />
          ) : (
            <ListItemButton
              key={item.key}
              selected={selectedKey === item.key}
              onClick={() => {
                navigate(item.key);
                onItemClick?.();
              }}
              sx={{
                mx: 1,
                my: 0.25,
                borderRadius: 2,
                gap: 1.5,
                '&.Mui-selected': {
                  bgcolor: 'primary.main',
                  color: 'primary.contrastText',
                  '& .MuiListItemIcon-root': { color: 'primary.contrastText' },
                  '&:hover': { bgcolor: 'primary.dark' },
                },
              }}
            >
              <ListItemIcon sx={{ minWidth: 0, color: 'inherit' }}>
                <item.icon size={18} aria-hidden />
              </ListItemIcon>
              <ListItemText
                primary={item.label}
                primaryTypographyProps={{ fontSize: 14, fontWeight: 500 }}
              />
            </ListItemButton>
          ),
        )}
      </List>
    </Box>
  );

  const drawerSx = {
    width: layout.siderWidth,
    flexShrink: 0,
    '& .MuiDrawer-paper': {
      width: layout.siderWidth,
      boxSizing: 'border-box',
      // MUI 永久 Drawer 纸面默认 position: fixed(top:0)；
      // 全宽 AppBar 会遮住首项。这里把纸面下移至 AppBar 之下。
      top: layout.headerHeight,
      height: `calc(100vh - ${layout.headerHeight}px)`,
      borderRight: '1px solid',
      borderColor: 'divider',
      backgroundImage: 'none',
    },
  };

  const avatarBg = user?.role === 'super_admin'
    ? 'linear-gradient(135deg, #B5483A, #D98A5E)'
    : `linear-gradient(135deg, ${theme.palette.primary.main}, ${theme.palette.primary.light})`;

  return (
    <ReadingTabsProvider>
      <Box sx={{ display: 'flex', flexDirection: 'column', height: '100vh', overflow: 'hidden' }}>
      <a href="#main-content" className="skip-link">
        跳转到主内容
      </a>

      <AppBar
        position="sticky"
        elevation={0}
        sx={{
          zIndex: (t) => t.zIndex.drawer + 1,
          bgcolor: 'background.paper',
          borderBottom: '1px solid',
          borderColor: 'divider',
          boxShadow: '0 1px 2px rgba(200,16,46,0.04), 0 2px 8px rgba(200,16,46,0.05)',
        }}
      >
        <Toolbar sx={{ height: layout.headerHeight, px: { xs: 2, sm: 3 }, gap: 1 }}>
          {isMobile && (
            <IconButton
              edge="start"
              onClick={() => setMobileOpen(true)}
              aria-label="打开导航菜单"
              sx={{ mr: 0.5 }}
            >
              <MenuIcon />
            </IconButton>
          )}

          <Box sx={{ display: 'flex', alignItems: 'center', gap: 1, flexShrink: 0 }}>
            <Box
              component="img"
              src={logoStation}
              alt="山西广播电视台"
              sx={{ height: 40, width: 'auto', objectFit: 'contain', display: 'block' }}
            />
            <Box
              component="span"
              sx={{ fontFamily: "'Noto Serif SC', serif", fontSize: 19, fontWeight: 600, color: 'text.primary', letterSpacing: '0.02em' }}
            >
              热点发现平台
            </Box>
          </Box>

          <Box sx={{ flexGrow: 1 }} />

          {authLoading ? (
            <CircularProgress size={24} />
          ) : isAuthenticated ? (
            <>
              <Box
                onClick={(e) => setAnchorEl(e.currentTarget)}
                sx={{
                  display: 'flex',
                  alignItems: 'center',
                  gap: 1,
                  cursor: 'pointer',
                  p: '4px 10px 4px 4px',
                  borderRadius: 3,
                  '&:hover': { bgcolor: 'rgba(200,16,46,0.05)' },
                }}
                aria-label="用户菜单"
                role="button"
                tabIndex={0}
                onKeyDown={(e) => (e.key === 'Enter' || e.key === ' ') && setAnchorEl(e.currentTarget)}
              >
                <Avatar
                  src={user?.avatar || undefined}
                  sx={{ width: 36, height: 36, fontSize: 15, fontWeight: 600, backgroundImage: avatarBg, boxShadow: 1 }}
                >
                  <UserCircle size={20} />
                </Avatar>
                {!isMobile && (
                  <>
                    <Box sx={{ lineHeight: 1.1 }}>
                      <Box sx={{ fontSize: 14, fontWeight: 500, color: 'text.primary' }}>
                        {user?.nickname || user?.username || '用户'}
                      </Box>
                      {user?.role === 'super_admin' && (
                        <Box sx={{ fontSize: 11, fontWeight: 500, color: 'primary.main', display: 'inline-flex', alignItems: 'center', gap: 0.25 }}>
                          <ShieldCheck size={11} /> 超级管理员
                        </Box>
                      )}
                    </Box>
                    <ChevronDown size={16} style={{ opacity: 0.5 }} />
                  </>
                )}
              </Box>
              <Menu
                anchorEl={anchorEl}
                open={Boolean(anchorEl)}
                onClose={() => setAnchorEl(null)}
                anchorOrigin={{ vertical: 'bottom', horizontal: 'right' }}
                transformOrigin={{ vertical: 'top', horizontal: 'right' }}
                slotProps={{ paper: { sx: { mt: 1, minWidth: 200, borderRadius: 2 } } }}
              >
                <Box sx={{ px: 2, py: 1.5, bgcolor: 'rgba(200,16,46,0.05)', mx: 1, mb: 0.5, borderRadius: 2, display: 'flex', alignItems: 'center', gap: 1.5 }}>
                  <Avatar
                    src={user?.avatar || undefined}
                    sx={{ width: 40, height: 40, fontSize: 16, fontWeight: 600, backgroundImage: avatarBg, boxShadow: 1, flexShrink: 0 }}
                  >
                    <UserCircle size={22} />
                  </Avatar>
                  <Box sx={{ minWidth: 0 }}>
                    <Box sx={{ fontSize: 14, fontWeight: 600, color: 'text.primary' }}>
                      {user?.nickname || user?.username || '用户'}
                    </Box>
                  </Box>
                </Box>
                <MenuItem onClick={() => { setAnchorEl(null); navigate('/profile'); }}>
                  <UserCircle size={16} style={{ marginRight: 8 }} /> 个人中心
                </MenuItem>
                <Divider />
                <MenuItem
                  onClick={() => { setAnchorEl(null); logout(); navigate('/login'); }}
                  sx={{ color: 'error.main' }}
                >
                  <LogOut size={16} style={{ marginRight: 8 }} /> 退出登录
                </MenuItem>
              </Menu>
            </>
          ) : (
            <Button variant="contained" onClick={() => navigate('/login')} sx={{ borderRadius: 2, height: 40 }}>
              登录
            </Button>
          )}
        </Toolbar>
      </AppBar>

      <Box sx={{ display: 'flex', flex: 1, minHeight: 0, width: '100%' }}>
        <Box component="nav" sx={{ width: { sm: layout.siderWidth }, flexShrink: { sm: 0 } }}>
          <Drawer
            variant={isMobile ? 'temporary' : 'permanent'}
            open={isMobile ? mobileOpen : true}
            onClose={() => setMobileOpen(false)}
            ModalProps={{ keepMounted: true }}
            sx={drawerSx}
          >
            <Box sx={{ display: 'flex', flexDirection: 'column', height: '100%' }}>
              <Box sx={{ flexGrow: 1, minHeight: 0 }}>{renderNavList(() => setMobileOpen(false))}</Box>
              <Box
                sx={{
                  p: 2,
                  borderTop: '1px solid',
                  borderColor: 'divider',
                  display: 'flex',
                  flexDirection: 'column',
                  alignItems: 'center',
                  gap: 0.5,
                }}
              >
                <Box
                  component="img"
                  src={lightPillar}
                  alt="装饰图"
                  sx={{ height: 36, width: 'auto', opacity: 0.85, filter: isDark ? 'brightness(0) invert(1)' : 'none' }}
                />
                <Box sx={{ fontSize: 11, color: 'text.secondary', textAlign: 'center' }}>
                  山西广播电视台 · 热点发现平台
                </Box>
              </Box>
            </Box>
          </Drawer>
        </Box>

        <Box sx={{ display: 'flex', flexDirection: 'column', flexGrow: 1, minHeight: 0, minWidth: 0, width: '100%' }}>
          <ReadingTabBar />
          <Box
            ref={mainScrollRef}
            component="main"
            sx={{
              flexGrow: 1,
              overflowY: 'auto',
              overflowX: 'hidden',
              minHeight: 0,
              minWidth: 0,
              p: { xs: 2, sm: 3 },
            }}
          >
            <main id="main-content" tabIndex={-1} className={`app-main ${wideLayout ? 'wide' : 'narrow'}`} style={{ outline: 'none' }}>
              <Outlet />
            </main>
          </Box>
        </Box>

        {/* 全局回到顶部悬浮按钮：绑定主滚动容器，所有页面通用 */}
        <IconButton
          aria-label="返回顶部"
          title="返回顶部"
          onClick={scrollToTop}
          sx={{
            position: 'fixed',
            // 回到顶部按钮移至内容区左下角，避开右下角的 MaxKB 浮窗球/对话面板，避免重叠。
            // zIndex 仍高于 MaxKB 浮窗面板(z-index=10000)，展开对话面板时不会被覆盖。
            // 与内容区边界保持约 24px 呼吸间距（内容区内边距 xs:16/sm:24），避免紧贴左下角圆角。
            // 桌面端左侧为 260px 永久功能页栏，需把 left 偏移一个侧栏宽度再留间距；
            // 垂直仍与 MaxKB 浮窗球大致同高（仅略上移），移动端无侧栏用 40。
            bottom: { xs: 40, sm: 48 },
            left: { xs: 40, sm: `calc(${layout.siderWidth}px + 48px)` },
            zIndex: 10001,
            width: 44,
            height: 44,
            borderRadius: '50%',
            color: 'primary.contrastText',
            bgcolor: 'primary.main',
            boxShadow: '0 4px 14px rgba(200,16,46,0.28)',
            opacity: showBackTop ? 1 : 0,
            transform: showBackTop ? 'translateY(0)' : 'translateY(12px)',
            pointerEvents: showBackTop ? 'auto' : 'none',
            transition: 'opacity .25s ease, transform .25s ease, background-color .2s',
            '&:hover': { bgcolor: 'primary.dark' },
            '&:focus-visible': { outline: '2px solid', outlineColor: 'primary.light', outlineOffset: 2 },
          }}
        >
          <ArrowUp size={20} aria-hidden />
        </IconButton>

        {/* MaxKB 智能体浮窗：登录后全站常驻的问答入口（脚本由 MaxKB 服务端注入） */}
        <MaxKBEmbed />
      </Box>
    </Box>
    </ReadingTabsProvider>
  );
}
