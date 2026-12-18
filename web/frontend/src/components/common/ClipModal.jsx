/**
 * 收藏素材片段弹窗（仿 FavoriteModal 风格）：预览摘录 + 标签 + 备注。
 */
import { useEffect, useState } from 'react';
import {
  Autocomplete,
  Box,
  Button,
  Chip,
  Dialog,
  DialogActions,
  DialogContent,
  DialogTitle,
  Stack,
  TextField,
  Typography,
} from '@mui/material';
import { useTheme } from '@mui/material/styles';
import { Quote } from 'lucide-react';

const DEFAULT_TAGS = ['重要', '待阅读', '已阅读', 'AI', '科技', '财经', '生活'];

export default function ClipModal({ visible, excerpt, sourceTitle, onCancel, onConfirm }) {
  const { brand } = useTheme();
  const cta = brand?.cta?.main || '#C2683F';
  const [tags, setTags] = useState([]);
  const [remark, setRemark] = useState('');

  useEffect(() => {
    if (visible) {
      setTags([]);
      setRemark('');
    }
  }, [visible]);

  const handleConfirm = () => {
    onConfirm?.(tags, remark);
  };

  return (
    <Dialog open={visible} onClose={onCancel} maxWidth="sm" fullWidth>
      <DialogTitle sx={{ fontFamily: "'Noto Serif SC', serif", fontWeight: 600 }}>
        收藏素材片段
      </DialogTitle>
      <DialogContent dividers>
        <Stack spacing={2} sx={{ pt: 1 }}>
          {sourceTitle && (
            <Typography variant="caption" color="text.secondary">
              来源：{sourceTitle}
            </Typography>
          )}
          <Box className="clip-preview">
            <Quote size={14} />
            <Typography variant="body2" sx={{ fontStyle: 'italic' }}>
              {excerpt}
            </Typography>
          </Box>
          <Autocomplete
            multiple
            freeSolo
            options={DEFAULT_TAGS}
            value={tags}
            onChange={(_, v) => setTags(v)}
            renderInput={(params) => (
              <TextField {...params} label="标签" placeholder="添加标签（可自定义，回车确认）" size="small" />
            )}
            renderTags={(value, getTagProps) =>
              value.map((option, index) => (
                <Chip
                  key={option}
                  label={option}
                  size="small"
                  {...getTagProps({ index })}
                  sx={{ borderRadius: '999px' }}
                />
              ))
            }
          />
          <TextField
            label="备注"
            placeholder="添加备注说明（可选）"
            multiline
            minRows={3}
            value={remark}
            onChange={(e) => setRemark(e.target.value)}
            fullWidth
          />
        </Stack>
      </DialogContent>
      <DialogActions sx={{ px: 3, py: 2 }}>
        <Button onClick={onCancel} sx={{ borderRadius: 2 }}>
          取消
        </Button>
        <Button
          variant="contained"
          onClick={handleConfirm}
          sx={{ borderRadius: 2, bgcolor: cta, '&:hover': { bgcolor: brand?.cta?.hover || '#A9572F' } }}
        >
          确认收藏
        </Button>
      </DialogActions>
    </Dialog>
  );
}
