/**
 * 视图模式切换器（卡片/列表）。替代裸 button + antd Tooltip + CSS。
 * 改用 MUI ToggleButtonGroup，focus-visible 焦点环已在主题层全局处理。
 */
import { ToggleButton, ToggleButtonGroup, Tooltip } from '@mui/material';
import { LayoutGrid, List, Rows3 } from 'lucide-react';
import { useTheme } from '@mui/material/styles';

const MODES = [
  { value: 'card', Icon: LayoutGrid, label: '卡片视图', shortcut: 'V' },
  { value: 'list', Icon: List, label: '列表视图', shortcut: 'V' },
  { value: 'grouped', Icon: Rows3, label: '分组视图（按平台分块）', shortcut: 'G' },
];

export default function ViewModeSwitcher({ value = 'card', onChange, size = 16, disabled = false }) {
  const { brand } = useTheme();
  const cta = brand?.cta?.main || '#C2683F';

  const handleChange = (_, next) => {
    if (next != null && next !== value) onChange?.(next);
  };

  return (
    <ToggleButtonGroup
      value={value}
      exclusive
      onChange={handleChange}
      disabled={disabled}
      size="small"
      aria-label="视图模式切换"
      sx={{
        bgcolor: 'background.paper',
        border: '1px solid',
        borderColor: 'divider',
        borderRadius: 2,
        p: 0.25,
        '& .MuiToggleButton-root': {
          border: 'none',
          borderRadius: '8px',
          px: 1.25,
          color: 'text.secondary',
          '&.Mui-selected': {
            bgcolor: `${cta}1A`,
            color: cta,
            '&:hover': { bgcolor: `${cta}26` },
          },
        },
      }}
    >
      {MODES.map(({ value: modeValue, Icon, label, shortcut }) => (
        <Tooltip key={modeValue} title={`${label} (${shortcut})`} placement="top">
          <ToggleButton value={modeValue} aria-label={label}>
            <Icon size={size} aria-hidden="true" />
          </ToggleButton>
        </Tooltip>
      ))}
    </ToggleButtonGroup>
  );
}
