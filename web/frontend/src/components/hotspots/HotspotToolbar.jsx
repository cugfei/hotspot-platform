/**
 * 热榜工具栏（森系编辑风）。替代 antd Input.Search/Segmented/Select/Tag/Tooltip，
 * 改用 MUI：ToggleButtonGroup(分段) + TextField(搜索) + Select(平台/趋势/排序) + Chip(时间) + IconButton。
 * 保留 props 契约与键盘可达性。
 */
import { useState } from 'react';
import {
  Box,
  Button,
  Chip,
  IconButton,
  InputAdornment,
  Select,
  MenuItem,
  Stack,
  TextField,
  Tooltip,
  ToggleButton,
  ToggleButtonGroup,
  Typography,
} from '@mui/material';
import { Check, ClearAll, DarkMode, Keyboard, LightMode, Maximize, Minimize, Search, Sort } from '@mui/icons-material';
import { usePreferences } from '../../contexts/PreferencesContext';
import ViewModeSwitcher from '../common/ViewModeSwitcher';

const TREND_LABELS = { up: '上升', down: '下降', flat: '持平', new: '新增' };
const SORT_OPTIONS = [
  { value: 'default', label: '默认排序' },
  { value: 'heat', label: '热度 ↓' },
  { value: 'heat-asc', label: '热度 ↑' },
  { value: 'time', label: '最新' },
];

export default function HotspotToolbar({
  viewMode,
  onViewModeChange,
  filterMode = 'keyword',
  onFilterModeChange,
  onSearch,
  onSearchCommit,
  lastFetchTime,
  nextFetchTime,
  selectedTrends,
  onTrendsChange,
  selectedPlatforms,
  onPlatformsChange,
  availablePlatforms = [],
  onReset,
  hasActiveFilters = false,
  sortBy = 'default',
  onSortChange,
  searchHistory = [],
  onClearSearchHistory,
}) {
  const { isDark, toggleTheme, wideLayout, toggleWideLayout, keyboardShortcutsEnabled } = usePreferences();
  const [keyword, setKeyword] = useState('');

  const applySearch = (value) => {
    setKeyword(value);
    onSearch?.(value);
  };

  return (
    <Box role="toolbar" aria-label="热榜筛选工具栏">
      <Box
        sx={{
          display: 'flex',
          flexWrap: 'wrap',
          gap: 2,
          alignItems: 'center',
          justifyContent: 'space-between',
          mb: 1.5,
        }}
      >
        <Stack direction="row" spacing={1.5} flexWrap="wrap" useFlexGap alignItems="center">
          {/* 筛选模式：关键词 / AI */}
          <ToggleButtonGroup
            size="small"
            exclusive
            value={filterMode}
            onChange={(_, v) => v != null && onFilterModeChange?.(v)}
            sx={{
              borderRadius: 2,
              border: '1px solid',
              borderColor: 'divider',
              p: 0.25,
              '& .MuiToggleButton-root': {
                border: 'none',
                borderRadius: '8px',
                px: 1.5,
                textTransform: 'none',
                '&.Mui-selected': { bgcolor: 'primary.main', color: 'primary.contrastText', '&:hover': { bgcolor: 'primary.dark' } },
              },
            }}
            aria-label="筛选模式"
          >
            <ToggleButton value="keyword">关键词</ToggleButton>
            <ToggleButton value="ai">AI 筛选</ToggleButton>
          </ToggleButtonGroup>

          <ViewModeSwitcher value={viewMode} onChange={onViewModeChange} size={16} />

          <TextField
            size="small"
            placeholder={`搜索热点${keyboardShortcutsEnabled ? ' (按 / 聚焦)' : ''}`}
            value={keyword}
            onChange={(e) => applySearch(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === 'Enter') {
                onSearchCommit?.(keyword);
              }
            }}
            slotProps={{
              input: {
                startAdornment: (
                  <InputAdornment position="start">
                    <Search fontSize="small" />
                  </InputAdornment>
                ),
              },
            }}
            sx={{ width: { xs: 180, sm: 240 } }}
            inputProps={{ 'aria-label': '搜索热点' }}
          />

          <Select
            size="small"
            displayEmpty
            value={sortBy}
            onChange={(e) => onSortChange?.(e.target.value)}
            sx={{ minWidth: 130 }}
            inputProps={{ 'aria-label': '排序方式' }}
          >
            {SORT_OPTIONS.map((o) => (
              <MenuItem key={o.value} value={o.value}>{o.label}</MenuItem>
            ))}
          </Select>
          <Sort fontSize="small" color="action" />

          <Select
            multiple
            size="small"
            displayEmpty
            value={selectedPlatforms}
            onChange={(e) => onPlatformsChange?.(typeof e.target.value === 'string' ? [] : e.target.value)}
            renderValue={(vals) => (
              vals.length === 0 ? (
                <Box component="span" sx={{ color: 'text.disabled' }}>选择平台（多选）</Box>
              ) : (
                <Box sx={{ display: 'flex', flexWrap: 'wrap', gap: 0.5, maxWidth: 320 }}>
                  {vals.map((v) => (
                    <Chip
                      key={v}
                      size="small"
                      color="primary"
                      variant="filled"
                      label={<Box sx={{ display: 'inline-flex', alignItems: 'center', gap: 0.25 }}><Check sx={{ fontSize: 14 }} />{v}</Box>}
                      sx={{ height: 22, borderRadius: '999px' }}
                    />
                  ))}
                </Box>
              )
            )}
            sx={{
              minWidth: 200,
              ...(selectedPlatforms.length > 0 && {
                '& .MuiOutlinedInput-notchedOutline': { borderColor: 'primary.main', borderWidth: 1.5 },
                '& .MuiSelect-select': { color: 'primary.main', fontWeight: 600 },
              }),
            }}
            inputProps={{ 'aria-label': '选择平台' }}
          >
            {availablePlatforms.map((platform) => (
              <MenuItem key={platform} value={platform} sx={{ gap: 1 }}>
                <Check sx={{ fontSize: 18, color: 'primary.main', visibility: selectedPlatforms.includes(platform) ? 'visible' : 'hidden' }} />
                {platform}
              </MenuItem>
            ))}
          </Select>

          <Select
            multiple
            size="small"
            displayEmpty
            value={selectedTrends}
            onChange={(e) => onTrendsChange?.(typeof e.target.value === 'string' ? [] : e.target.value)}
            renderValue={(vals) => (
              vals.length === 0 ? (
                <Box component="span" sx={{ color: 'text.disabled' }}>选择趋势（多选）</Box>
              ) : (
                <Box sx={{ display: 'flex', flexWrap: 'wrap', gap: 0.5, maxWidth: 280 }}>
                  {vals.map((v) => (
                    <Chip
                      key={v}
                      size="small"
                      color="primary"
                      variant="filled"
                      label={<Box sx={{ display: 'inline-flex', alignItems: 'center', gap: 0.25 }}><Check sx={{ fontSize: 14 }} />{TREND_LABELS[v] || v}</Box>}
                      sx={{ height: 22, borderRadius: '999px' }}
                    />
                  ))}
                </Box>
              )
            )}
            sx={{
              minWidth: 160,
              ...(selectedTrends.length > 0 && {
                '& .MuiOutlinedInput-notchedOutline': { borderColor: 'primary.main', borderWidth: 1.5 },
                '& .MuiSelect-select': { color: 'primary.main', fontWeight: 600 },
              }),
            }}
            inputProps={{ 'aria-label': '选择趋势' }}
          >
            {Object.entries(TREND_LABELS).map(([key, label]) => (
              <MenuItem key={key} value={key} sx={{ gap: 1 }}>
                <Check sx={{ fontSize: 18, color: 'primary.main', visibility: selectedTrends.includes(key) ? 'visible' : 'hidden' }} />
                {label}
              </MenuItem>
            ))}
          </Select>
        </Stack>

        <Stack direction="row" spacing={1} alignItems="center" flexWrap="wrap" useFlexGap>
          {hasActiveFilters && (
            <Button
              size="small"
              variant="outlined"
              color="primary"
              startIcon={<ClearAll fontSize="small" />}
              onClick={onReset}
              sx={{ borderRadius: '999px', textTransform: 'none' }}
            >
              清除筛选
            </Button>
          )}

          {lastFetchTime && (
            <Tooltip title={typeof lastFetchTime === 'object' ? lastFetchTime.absolute : ''}>
              <Chip label={`上次采集 ${typeof lastFetchTime === 'object' ? lastFetchTime.relative : lastFetchTime}`} size="small" color="primary" variant="outlined" />
            </Tooltip>
          )}
          {nextFetchTime && (
            <Tooltip title={typeof nextFetchTime === 'object' ? nextFetchTime.absolute : ''}>
              <Chip label={`下次采集 ${typeof nextFetchTime === 'object' ? nextFetchTime.relative : nextFetchTime}`} size="small" />
            </Tooltip>
          )}

          <Tooltip title={`${wideLayout ? '窄屏阅读' : '宽屏模式'} (W)`}>
            <IconButton onClick={toggleWideLayout} aria-label="切换宽屏" size="small">
              {wideLayout ? <Minimize fontSize="small" /> : <Maximize fontSize="small" />}
            </IconButton>
          </Tooltip>

          <Tooltip title={`${isDark ? '浅色模式' : '深色模式'} (D)`}>
            <IconButton onClick={toggleTheme} aria-label="切换主题" size="small">
              {isDark ? <LightMode fontSize="small" /> : <DarkMode fontSize="small" />}
            </IconButton>
          </Tooltip>

          {keyboardShortcutsEnabled && (
            <Tooltip title="键盘快捷键已启用">
              <Chip icon={<Keyboard fontSize="small" />} label="快捷键" size="small" variant="outlined" />
            </Tooltip>
          )}
        </Stack>
      </Box>

      {searchHistory.length > 0 && (
        <Box sx={{ display: 'flex', alignItems: 'center', gap: 1, flexWrap: 'wrap', mb: 0.5 }}>
          <Typography variant="caption" color="text.secondary">最近搜索：</Typography>
          {searchHistory.slice(0, 8).map((q, i) => (
            <Chip
              key={`${q}-${i}`}
              size="small"
              label={q}
              clickable
              onClick={() => applySearch(q)}
              sx={{ borderRadius: '999px' }}
            />
          ))}
          <Button size="small" color="inherit" onClick={onClearSearchHistory} sx={{ textTransform: 'none' }}>
            清除
          </Button>
        </Box>
      )}
    </Box>
  );
}
