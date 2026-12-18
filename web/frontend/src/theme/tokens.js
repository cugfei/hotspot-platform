/**
 * Design tokens — single source of truth for the 中国红 (China Red) editorial redesign.
 * Values mirror design-system/de-ai-redesign/DESIGN_SPEC.md §2–§5.
 * index.css :root variables are kept in sync with these values.
 */

const forest = {
  primary: '#C8102E', // 中国红
  primaryHover: '#A50D24',
  secondary: '#D6453E',
  cta: '#E0A100', // 金
  ctaHover: '#C68A00',
  background: '#FFF8F0', // 纸感暖白
  surface: '#FFFFFF',
  surfaceSubtle: '#FCEEEC',
  text: '#1A0A0A',
  textSecondary: '#6B4A47',
  textMuted: '#9B8580',
  border: '#E8D8D0',
  success: '#3FA66A',
  warning: '#FFB300',
  error: '#B5483A',
  info: '#C0392B',
};

const dark = {
  background: '#1A0E0E',
  surface: '#241414',
  surfaceSubtle: '#2E1A1A',
  text: '#FBF1F0',
  textSecondary: '#E0C7C5',
  // 提升暗底可读性：原 #B0918F 在 #1A0E0E 上约 4.4:1（临界不达标）→ #BF9F9C 达 ≥4.5:1
  textMuted: '#BF9F9C',
  border: '#3D2624',
  primary: '#FF7A7A', // 提亮红（暗底文字/标签可见）
  cta: '#FFC94D',
};

export const colors = {
  ...forest,
  dark,
  shadow: {
    soft: '0 4px 16px rgba(200,16,46,0.10)',
    card: '0 2px 8px rgba(200,16,46,0.08)',
    pop: '0 8px 28px rgba(200,16,46,0.14)',
    darkSoft: '0 2px 12px rgba(0,0,0,0.35)',
  },
};

// 平台色 — 社交平台品牌色（保留平台识别，不随主题变化）
export const platformColors = {
  weibo: { bg: 'rgba(192,57,43,0.10)', text: '#C0392B' },
  zhihu: { bg: 'rgba(31,111,178,0.10)', text: '#1F6FB2' },
  toutiao: { bg: 'rgba(178,58,46,0.10)', text: '#B23A2E' },
  douyin: { bg: 'rgba(120,120,130,0.10)', text: '#6B7280' },
  bilibili: { bg: 'rgba(194,92,130,0.10)', text: '#C25C82' },
};

// 暗色模式平台色：提亮文字 + 低透明度品牌色叠加暗表面（暗底对比度 ≥ 4.5:1，保留品牌色相）
export const platformColorsDark = {
  weibo:    { bg: 'rgba(255,138,138,0.14)', text: '#FF8A8A' },
  zhihu:    { bg: 'rgba(125,180,240,0.14)', text: '#7DB4F0' },
  toutiao:  { bg: 'rgba(255,158,138,0.14)', text: '#FF9E8A' },
  douyin:   { bg: 'rgba(184,190,201,0.16)', text: '#B8BEC9' },
  bilibili: { bg: 'rgba(242,155,192,0.14)', text: '#F29BC0' },
};

// 热度梯度：浅红 → 金 → 中国红（契合红调主题）
export const heatGradient = {
  low: '#E8A0A0',
  mid: '#FFB300',
  high: '#C8102E',
};

// 暗色模式热度梯度：提亮红 + 金（高分数字在暗底可读，对比度 ≥ 4.5:1）
export const heatGradientDark = {
  low: '#E8A0A0',
  mid: '#FFC94D',
  high: '#FF7A7A',
};

// 随主题切换的选择器：组件经 useTheme().brand.x(mode) 或本函数取对应档位
export const getPlatformColors = (mode) =>
  mode === 'dark' ? platformColorsDark : platformColors;
export const getHeatGradient = (mode) =>
  mode === 'dark' ? heatGradientDark : heatGradient;

export const fonts = {
  heading: "'Noto Serif SC', 'Songti SC', 'SimSun', serif",
  body: "'Inter', 'Source Han Sans SC', 'PingFang SC', 'Microsoft YaHei', -apple-system, BlinkMacSystemFont, 'Segoe UI', sans-serif",
  code: "'JetBrains Mono', 'Fira Code', 'Consolas', monospace",
};

export const radius = { sm: 8, md: 12, lg: 16, xl: 20, pill: 999 };

export const layout = {
  headerHeight: 64,
  siderWidth: 260,
  siderCollapsed: 56,
  contentMaxWidth: 1280, // wideLayout
  contentNarrowWidth: 760, // 阅读/详情窄栏
};

export const motion = {
  fast: '150ms',
  base: '200ms',
  slow: '300ms',
  easing: 'cubic-bezier(0.4, 0, 0.2, 1)',
};

export const focusRing = '2px solid rgba(200,16,46,0.45)';
