/**
 * MUI v7 主题：以 design-system/de-ai-redesign/DESIGN_SPEC.md 的 forest 令牌为唯一来源，
 * 构建亮 / 暗双主题。所有组件经 theme 取色，杜绝硬编码。
 *
 * 视觉方向：森系轻奢（Forest Luxe）+ 适度微发光（见 plan.md）。
 * 借鉴 TDesign 的可取之处：舒适默认内边距、清晰操作可感知（focus-visible 焦点环）、
 * 克制的动效节奏，融入 MUI 组件覆盖层。
 *
 * 自定义扩展挂在 theme.brand 上（cta / heatGradient / platformColors / radius / focusRing），
 * 组件通过 useTheme().brand 取用，保持令牌单一来源。
 */
import { createTheme } from '@mui/material/styles';
import {
  colors,
  getPlatformColors,
  getHeatGradient,
  radius,
  focusRing,
} from './tokens';

const forest = colors; // 含 light forest、dark、shadow
const dark = colors.dark;

function buildPalette(mode) {
  const isDark = mode === 'dark';
  const c = isDark ? dark : forest;

  return {
    mode,
    primary: {
      main: isDark ? '#E23B4E' : forest.primary,
      // 亮色下显式给出 hover / 提亮档；暗色下补充 dark 档供按钮 hover 等白字场景达 AA
      ...(isDark
        ? { light: '#FF7A7A', dark: '#C8102E' }
        : { dark: forest.primaryHover, light: '#FF6B6B' }),
      contrastText: '#FFFFFF',
    },
    secondary: {
      main: c.secondary ?? forest.secondary,
      contrastText: '#FFFFFF',
    },
    success: { main: forest.success },
    warning: { main: forest.warning },
    // 暗色下 error/info 提亮，避免在暗底不可见（原先 #B5483A / #C0392B 仅约 3.3:1）
    error: { main: isDark ? '#FF6B6B' : forest.error },
    info: { main: isDark ? '#FF8A8A' : forest.info },
    background: {
      default: c.background,
      paper: c.surface,
    },
    text: {
      primary: c.text,
      secondary: c.textSecondary,
      disabled: c.textMuted,
    },
    divider: c.border,
  };
}

function buildTypography() {
  const serif = "'Noto Serif SC', 'Songti SC', 'SimSun', serif";
  const sans =
    "'Inter', 'Source Han Sans SC', 'PingFang SC', 'Microsoft YaHei', -apple-system, BlinkMacSystemFont, 'Segoe UI', sans-serif";
  return {
    fontFamily: sans,
    h1: { fontFamily: serif, fontSize: 28, fontWeight: 600, lineHeight: 1.25, letterSpacing: '0.02em' },
    h2: { fontFamily: serif, fontSize: 22, fontWeight: 600, lineHeight: 1.25, letterSpacing: '0.02em' },
    h3: { fontFamily: serif, fontSize: 18, fontWeight: 600, lineHeight: 1.3 },
    h4: { fontFamily: serif, fontSize: 16, fontWeight: 600, lineHeight: 1.3 },
    h5: { fontFamily: serif, fontSize: 15, fontWeight: 600 },
    h6: { fontFamily: serif, fontSize: 14, fontWeight: 600 },
    body1: { fontSize: 15, lineHeight: 1.7 },
    body2: { fontSize: 14, lineHeight: 1.7 },
    caption: { fontSize: 12, lineHeight: 1.5 },
    button: { textTransform: 'none', fontWeight: 600 },
    overline: { fontSize: 12, fontWeight: 600, letterSpacing: '0.08em' },
  };
}

function buildComponents(mode) {
  const isDark = mode === 'dark';
  const ring = isDark ? '2px solid rgba(255,122,122,0.55)' : focusRing;
  return {
    MuiButton: {
      defaultProps: { disableElevation: true },
      styleOverrides: {
        root: {
          borderRadius: 12,
          fontWeight: 600,
          textTransform: 'none',
          // TDesign 借鉴：舒适的可点击高度
          minHeight: 40,
          paddingInline: 18,
        },
      },
    },
    MuiCard: {
      styleOverrides: {
        root: {
          borderRadius: 16,
          border: '1px solid',
          borderColor: 'divider',
          backgroundImage: 'none',
        },
      },
    },
    MuiPaper: {
      styleOverrides: { root: { borderRadius: 16, backgroundImage: 'none' } },
    },
    MuiChip: {
      defaultProps: { size: 'small' },
      styleOverrides: { root: { borderRadius: 999, fontWeight: 500 } },
    },
    MuiTextField: {
      defaultProps: { size: 'medium' },
    },
    // 清晰焦点环：键盘可见、鼠标点击不显示（借鉴 TDesign 操作可感知性）
    MuiButtonBase: {
      styleOverrides: {
        root: {
          '&:focus-visible': {
            outline: ring,
            outlineOffset: 2,
          },
        },
      },
    },
  };
}

export function buildMuiTheme(mode = 'light') {
  const isDark = mode === 'dark';

  const theme = createTheme({
    palette: buildPalette(mode),
    typography: buildTypography(),
    shape: { borderRadius: 12 },
    breakpoints: {
      values: { xs: 0, sm: 768, md: 1024, lg: 1440, xl: 1920 },
    },
    components: buildComponents(mode),
  });

  // 阴影层次（森系低反差柔光；暗色降透明度改用黑底柔光）
  theme.shadows[1] = isDark ? '0 1px 6px rgba(0,0,0,0.30)' : forest.shadow.card;
  theme.shadows[2] = isDark ? '0 2px 12px rgba(0,0,0,0.35)' : forest.shadow.soft;
  theme.shadows[3] = isDark ? '0 6px 20px rgba(0,0,0,0.42)' : forest.shadow.pop;

  // 自定义品牌扩展（组件经 useTheme().brand 取用）
  theme.brand = {
    cta: { main: isDark ? dark.cta : forest.cta, hover: isDark ? '#E0A07C' : forest.ctaHover },
    // 随主题切换的选择器（组件传入 theme.palette.mode）
    heatGradient: (mode) => getHeatGradient(mode),
    platformColors: (mode) => getPlatformColors(mode),
    radius,
    focusRing,
    // 森系轻奢：可复用的柔和渐变 / 微发光（组件按需取用）
    gradients: {
      cta: `linear-gradient(135deg, ${forest.cta}, ${forest.ctaHover})`,
      red: `linear-gradient(135deg, ${forest.primary}, ${forest.secondary})`,
      heroLight: `linear-gradient(135deg, rgba(200,16,46,0.10), rgba(224,161,0,0.12))`,
      heroDark: `linear-gradient(135deg, rgba(255,122,122,0.16), rgba(255,201,77,0.14))`,
    },
    glow: {
      cta: `0 8px 24px rgba(224,161,0,0.28)`,
      red: `0 8px 24px rgba(200,16,46,0.18)`,
    },
  };

  return theme;
}

export default buildMuiTheme;
