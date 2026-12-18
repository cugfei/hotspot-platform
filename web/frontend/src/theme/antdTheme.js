import { theme as antTheme } from 'antd';
import { colors, radius, layout, fonts, motion, focusRing } from './tokens';

const focusRingColor = 'rgba(200,16,46,0.40)';

export function buildAntdTheme(isDark) {
  const c = isDark ? { ...colors, ...colors.dark } : colors;
  return {
    algorithm: isDark ? antTheme.darkAlgorithm : antTheme.defaultAlgorithm,
    token: {
      colorPrimary: isDark ? '#E23B4E' : c.primary,
      colorSuccess: colors.success,
      colorWarning: colors.warning,
      colorError: colors.error,
      colorInfo: colors.secondary,
      colorLink: isDark ? '#FF8A8A' : c.primary,
      borderRadius: radius.md,
      borderRadiusLG: radius.lg,
      fontFamily: fonts.body,
      fontFamilyCode: fonts.code,
      colorBgContainer: c.surface,
      colorBgElevated: c.surface,
      colorBgLayout: c.background,
      colorBgTextHover: c.surfaceSubtle,
      colorBgSubtle: c.surfaceSubtle,
      colorText: c.text,
      colorTextSecondary: c.textSecondary,
      colorTextTertiary: c.textMuted,
      colorBorder: c.border,
      colorBorderSecondary: c.border,
      controlHeight: 40,
      controlOutline: focusRingColor,
      wireframe: false,
      motionDurationMid: motion.base,
      motionDurationSlow: motion.slow,
      boxShadow: colors.shadow.pop,
      boxShadowSecondary: colors.shadow.card,
    },
    components: {
      Layout: {
        headerHeight: layout.headerHeight,
        headerBg: c.surface,
        bodyBg: c.background,
        siderBg: c.surface,
        triggerBg: c.surfaceSubtle,
        triggerColor: c.textSecondary,
      },
      Menu: {
        itemBorderRadius: radius.md,
        itemMarginInline: 10,
        itemSelectedBg: 'rgba(200,16,46,0.12)',
        itemSelectedColor: isDark ? '#FF8A8A' : c.primary,
        itemHoverBg: c.surfaceSubtle,
        itemHoverColor: c.text,
        itemHeight: 44,
        iconSize: 18,
      },
      Card: {
        borderRadiusLG: radius.lg,
        headerBg: 'transparent',
        colorBorderSecondary: c.border,
      },
      Button: {
        borderRadius: radius.md,
        controlHeight: 40,
        primaryShadow: 'none',
        defaultHoverBorderColor: c.primary,
        defaultHoverColor: c.primary,
      },
      Tabs: {
        inkBarColor: c.primary,
        itemSelectedColor: c.text,
        itemColor: c.textSecondary,
        itemHoverColor: c.primary,
        titleFontSize: 15,
      },
      Tag: {
        borderRadiusSM: radius.pill,
        defaultBg: c.surfaceSubtle,
        defaultColor: c.textSecondary,
      },
      Input: {
        borderRadius: radius.md,
        colorBorder: c.border,
        activeBorderColor: c.primary,
        hoverBorderColor: c.primary,
      },
      Select: {
        borderRadius: radius.md,
        optionSelectedBg: 'rgba(200,16,46,0.12)',
      },
      Table: {
        headerBg: c.surfaceSubtle,
        headerColor: c.textSecondary,
        headerSplitColor: 'transparent',
        rowHoverBg: c.surfaceSubtle,
        borderColor: c.border,
        cellPaddingBlock: 14,
      },
      Pagination: {
        itemActiveBg: isDark ? '#E23B4E' : c.primary,
        itemActiveColor: '#FFFFFF',
        borderRadius: radius.md,
      },
      Modal: {
        borderRadiusLG: radius.lg,
        contentBg: c.surface,
        headerBg: c.surface,
        maskBg: 'rgba(26,14,14,0.45)',
        boxShadow: colors.shadow.pop,
      },
      Drawer: {
        borderRadiusLG: radius.lg,
        colorBgElevated: c.surface,
        maskBg: 'rgba(26,14,14,0.45)',
      },
      Segmented: {
        itemSelectedBg: c.surface,
        itemSelectedColor: c.primary,
        trackBg: c.surfaceSubtle,
        borderRadius: radius.md,
      },
      Tooltip: {
        colorBgSpotlight: c.text,
        colorTextLightSolid: c.background,
      },
      Empty: {
        colorText: c.textMuted,
      },
      Badge: {
        colorError: colors.error,
        statusSuccessBg: colors.success,
      },
    },
  };
}
