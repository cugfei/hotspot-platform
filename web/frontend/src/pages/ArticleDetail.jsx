import { useState, useEffect, useLayoutEffect, useRef, memo } from 'react';
import { useParams, useNavigate, useSearchParams } from 'react-router-dom';
import {
  Alert,
  Box,
  Button,
  Card,
  CircularProgress,
  Dialog,
  DialogContent,
  Drawer,
  IconButton,
  Skeleton,
  Snackbar,
  Stack,
  Typography,
  useTheme,
} from '@mui/material';
import {
  ArrowLeft,
  BookMarked,
  BookmarkPlus,
  X as Close,
  ExternalLink,
  FileText,
  Heart,
  ImageOff,
  Play,
  PlayCircle,
  RefreshCw,
} from 'lucide-react';
import ReactMarkdown from 'react-markdown';
import remarkGfm from 'remark-gfm';
import rehypeRaw from 'rehype-raw';
import rehypeSanitize from 'rehype-sanitize';
import { defaultSchema } from 'rehype-sanitize';
import PageHeader from '../components/common/PageHeader';
import ArticleClipsRail from '../components/article/ArticleClipsRail';
import ClipModal from '../components/common/ClipModal';
import { getArticleById, refetchArticle } from '../services/articles';
import { getWechatArticleDetail, fetchWechatArticleContent, getWechatArticleAnalysis, analyzeWechatArticle } from '../services/wechat';
import { getRssArticleDetail, triggerRssSync } from '../services/rss';
import { getMediaUrl } from '../services/media';
import enhanceProse from '../utils/proseEnhancer';
import { useFavorites, PLATFORM_LABELS } from '../contexts/FavoritesContext';
import { useReadingTabs } from '../contexts/ReadingTabsContext';
import FavoriteModal from '../components/common/FavoriteModal';
import { useToast } from '../components/feedback/ToastProvider';
import EmptyState from '../components/feedback/EmptyState';
import ArticleAIAnalysis from '../components/article/ArticleAIAnalysis';

/**
 * 从代理 URL 中还原原始图片地址（用于代理失败时回退到浏览器直连）。
 * 支持 /api/wechat/proxy-image?url=... 与 /api/media/proxy?url=...
 */
const getOriginalFromProxy = (url) => {
  if (!url || typeof url !== 'string') return null;
  try {
    const idx = url.indexOf('url=');
    if (idx === -1) return null;
    const decoded = decodeURIComponent(url.slice(idx + 4));
    return decoded && decoded.startsWith('http') ? decoded : null;
  } catch {
    return null;
  }
};

/**
 * 优化图片展示组件
 * - 点击放大预览 - 响应式布局 - 懒加载 - 骨架屏 - 加载失败降级
 * 注意：图片在加载中不可使用 display:none，否则配合 loading="lazy" 浏览器
 * 不会发起请求，导致骨架屏一直显示（灰色区域）且图片永不出现。
 */
const OptimizedImage = ({ src, alt, onImageClick, ...props }) => {
  const [imageError, setImageError] = useState(false);
  const [loading, setLoading] = useState(true);
  const [retried, setRetried] = useState(false);

  const baseUrl = src?.startsWith('/api/') ? src : (getMediaUrl(src) || src);
  const [currentUrl, setCurrentUrl] = useState(baseUrl);

  // 当 src 变化时重置状态
  useEffect(() => {
    setCurrentUrl(baseUrl);
    setImageError(false);
    setLoading(true);
    setRetried(false);
  }, [baseUrl]);

  const handleClick = () => {
    if (onImageClick) onImageClick(currentUrl);
    else if (currentUrl) window.open(currentUrl, '_blank');
  };

  const handleError = () => {
    if (!retried) {
      const original = getOriginalFromProxy(currentUrl);
      if (original && original !== currentUrl) {
        setRetried(true);
        setCurrentUrl(original);
        setLoading(true);
        return;
      }
    }
    setImageError(true);
    setLoading(false);
  };

  const renderFallback = () => (
    <Box
      sx={{
        width: '100%',
        maxWidth: props.width || '100%',
        minHeight: 120,
        display: 'flex',
        flexDirection: 'column',
        alignItems: 'center',
        justifyContent: 'center',
        bgcolor: 'action.hover',
        border: '1px dashed',
        borderColor: 'divider',
        borderRadius: 2,
        p: 2,
        cursor: 'pointer',
      }}
      onClick={handleClick}
    >
      <ImageOff size={32} color="#999" style={{ marginBottom: 8 }} />
      <Typography variant="body2" color="text.secondary">图片加载失败</Typography>
      <Typography variant="caption" color="text.secondary" sx={{ mt: 0.5 }}>点击访问原图</Typography>
      {currentUrl && <ExternalLink size={14} style={{ color: '#C8102E', marginTop: 6 }} />}
    </Box>
  );

  if (imageError || !currentUrl) {
    return renderFallback();
  }

  return (
    <Box sx={{ width: '100%', position: 'relative', minHeight: loading ? 200 : 'auto' }}>
      {loading && (
        <Skeleton
          variant="rectangular"
          width="100%"
          height={200}
          sx={{ borderRadius: 2, position: 'absolute', inset: 0 }}
        />
      )}
      <Box
        component="img"
        src={currentUrl}
        alt={alt || ''}
        loading="lazy"
        onClick={handleClick}
        onError={handleError}
        onLoad={() => setLoading(false)}
        sx={{
          width: '100%',
          height: 'auto',
          display: 'block',
          maxHeight: '70vh',        // 限制最大高度，避免长图过度拉长篇幅
          objectFit: 'contain',      // 等比缩放，超出部分留白而非裁切
          // 用 visibility 而非 display:none：隐藏时仍会发起请求并触发 onLoad，
          // 否则 lazy 图片在 display:none 下永不加载，骨架屏卡死成灰色区域。
          visibility: loading ? 'hidden' : 'visible',
          borderRadius: 2,
          cursor: 'pointer',
        }}
        {...props}
      />
    </Box>
  );
};

/**
 * 视频播放器组件：封面图 + 播放按钮覆盖层，点击在新窗口打开原始链接。
 */
const VideoPlayer = ({ url, poster, title }) => {
  const [posterError, setPosterError] = useState(false);

  const renderPlaceholder = () => (
    <Box
      sx={{
        width: '100%',
        aspectRatio: '16 / 9',
        bgcolor: 'action.hover',
        borderRadius: 3,
        display: 'flex',
        flexDirection: 'column',
        alignItems: 'center',
        justifyContent: 'center',
        cursor: 'pointer',
        boxShadow: 2,
        transition: 'transform .3s, box-shadow .3s',
        position: 'relative',
        overflow: 'hidden',
        '&:hover': { transform: 'scale(1.02)', boxShadow: 4 },
      }}
      onClick={() => window.open(url, '_blank')}
    >
      <PlayCircle size={64} color="#fff" style={{ filter: 'drop-shadow(0 2px 8px rgba(0,0,0,0.3))', marginBottom: 12 }} />
      <Typography sx={{ color: '#666', fontSize: 14 }}>{title || '点击播放视频'}</Typography>
      <Box
        sx={{
          position: 'absolute', top: '50%', left: '50%', transform: 'translate(-50%, -50%)',
          width: 80, height: 80, borderRadius: '50%', bgcolor: 'rgba(36,74,58,0.9)',
          display: 'flex', alignItems: 'center', justifyContent: 'center',
        }}
      >
        <Play size={32} color="#fff" fill="#fff" style={{ marginLeft: 4 }} />
      </Box>
    </Box>
  );

  if (!posterError && poster) {
    const posterUrl = getMediaUrl(poster) || poster;
    return (
      <Box
        sx={{
          width: '100%', position: 'relative', borderRadius: 3, overflow: 'hidden',
          boxShadow: 3, cursor: 'pointer', transition: 'transform .3s, box-shadow .3s',
          '&:hover': { transform: 'scale(1.02)', boxShadow: 6 },
        }}
        onClick={() => window.open(url, '_blank')}
      >
        <Box
          component="img"
          src={posterUrl}
          alt={title || '视频封面'}
          loading="lazy"
          onError={() => setPosterError(true)}
          sx={{ width: '100%', height: 'auto', display: 'block', borderRadius: 3 }}
        />
        <Box
          sx={{
            position: 'absolute', inset: 0, bgcolor: 'rgba(0,0,0,0.3)',
            display: 'flex', flexDirection: 'column', alignItems: 'center', justifyContent: 'center',
            transition: 'background-color .3s',
            '&:hover': { bgcolor: 'rgba(0,0,0,0.5)' },
          }}
        >
          <Box sx={{ width: 80, height: 80, borderRadius: '50%', bgcolor: 'rgba(200,16,46,0.95)', display: 'flex', alignItems: 'center', justifyContent: 'center', boxShadow: '0 4px 16px rgba(200,16,46,0.4)', mb: 1.5 }}>
            <Play size={36} color="#fff" fill="#fff" style={{ marginLeft: 4 }} />
          </Box>
          <Typography sx={{ color: '#fff', fontSize: 14, fontWeight: 500, textShadow: '0 2px 4px rgba(0,0,0,0.5)' }}>点击播放</Typography>
        </Box>
      </Box>
    );
  }

  return renderPlaceholder();
};

// 把连续“仅含单张图片”的段落聚合进 div.md-gallery（渲染期完成，避免手动搬运 React 受管 DOM）
function remarkGallery() {
  return (tree) => {
    const children = tree.children || [];
    const out = [];
    let i = 0;
    while (i < children.length) {
      const node = children[i];
      const isImagePara =
        node.type === 'paragraph' &&
        node.children &&
        node.children.length === 1 &&
        node.children[0].type === 'image';
      if (isImagePara) {
        const run = [node];
        let j = i + 1;
        while (
          j < children.length &&
          children[j].type === 'paragraph' &&
          children[j].children &&
          children[j].children.length === 1 &&
          children[j].children[0].type === 'image'
        ) {
          run.push(children[j]);
          j += 1;
        }
        if (run.length >= 2) {
          out.push({
            type: 'container',
            data: { hName: 'div', hProperties: { className: ['md-gallery'] } },
            children: run,
          });
          i = j;
          continue;
        }
      }
      out.push(node);
      i += 1;
    }
    tree.children = out;
  };
}

// 全站通用排版修正（非仅微信公众号）：正文首尾常见「记者 / 编辑 / 发布时间 / 来源」等
// 元数据被拆成多个独立 <p>，渲染后会出现不必要的分行。这里在渲染期把首尾连续的元数据
// 段落合并为「同一行内连续流动」的单个段落（仅容器过窄时自然折行，绝不强制截断），
// 并去除其中的 <br> 硬换行。该规则对所有来源（微信、RSS、财联社等）一律生效。
const META_RE =
  /(记者|编辑|发布时间|发布于|发布|来源|责编|校对|作者|出品|微信|公众号|原标题|刊发|转载|声明|策划|审核|美编|摄影|制图|海报|值班|统筹|责校|监制|主编|撰文|供图|通讯员|实习生|出品方|审校)/;
const META_MAX_LEN = 120; // 仅短段落视为元数据，避免误合并正文

function mdastText(node) {
  if (!node) return '';
  if (node.type === 'text') return node.value || '';
  if (node.children) return node.children.map(mdastText).join('');
  return '';
}

function isMetaParagraph(node) {
  if (node.type !== 'paragraph') return false;
  const text = mdastText(node).replace(/\s+/g, '');
  return text.length > 0 && text.length <= META_MAX_LEN && META_RE.test(text);
}

function remarkMetaMerge() {
  return (tree) => {
    const children = tree.children || [];
    if (!children.length) return;

    // 头部连续元数据段
    let headEnd = -1;
    for (let i = 0; i < children.length; i++) {
      if (isMetaParagraph(children[i])) headEnd = i;
      else break;
    }
    // 尾部连续元数据段
    let tailStart = -1;
    for (let i = children.length - 1; i >= 0; i--) {
      if (isMetaParagraph(children[i])) tailStart = i;
      else break;
    }

    const markMetaLine = (idx) => {
      const para = children[idx];
      para.data = {
        ...(para.data || {}),
        hProperties: { ...((para.data || {}).hProperties || {}), className: ['meta-line'] },
      };
    };
    const mergeRange = (from, to) => {
      if (to < from) return;
      // 单段元数据（如 markdown 软换行合并到同一段的「记者/编辑/发布时间」）：
      // 同样标记为 meta-line，避免被 proseEnhancer 误加首行缩进，并获得弱色样式
      if (to === from) {
        markMetaLine(from);
        return;
      }
      const run = children.slice(from, to + 1);
      const merged = [];
      run.forEach((para, idx) => {
        const kids = (para.children || []).filter((c) => c.type !== 'break'); // 去除硬换行
        if (idx > 0) merged.push({ type: 'text', value: ' ' }); // 字段间以空格连接
        merged.push(...kids);
      });
      children.splice(from, to - from + 1, {
        type: 'paragraph',
        data: { hProperties: { className: ['meta-line'] } },
        children: merged,
      });
    };

    // 整篇都是元数据：整体合并为一段
    if (headEnd === children.length - 1) {
      mergeRange(0, children.length - 1);
      return;
    }

    // 先合并尾部（索引大，不影响头部范围），再合并头部
    if (tailStart > 0) mergeRange(tailStart, children.length - 1);
    if (headEnd > 0) mergeRange(0, headEnd);
  };
}

// 栏目标签（章节小标题）识别：财联社/华尔街见闻等财经快讯平台常把「宏观新闻 / 行业新闻 /
// 公司新闻」等频道名渲染成普通段落，导致被 proseEnhancer 误判为正文、加上 2em 首行缩进，
// 且没有独立成行的视觉权重。这里在渲染期把这些「独立成段、内容为高置信栏目名的短行」
// 升级为 h3.section-label，天然独立成行、加粗、不缩进。
//
// 防误识别（与后端 normalize_markdown 一致）：
//   - 全局仅匹配「高置信栏目词」（带「新闻 / 市场 / 资讯」后缀，正文里独立成段概率≈0），
//     对所有平台安全，不会误伤微信/知乎等。
//   - 易误判的通用短词（独家 / 头条 / 要闻 / 早报 / 机构观点 …）已从全局移除；若某平台确有
//     需要，由后端 platform_rules 的 section_labels 注入（持久化为 heading，前端直接渲染）。
//   注：前端不持 platform 上下文，仅作为「存储仍是 paragraph 的历史数据」兜底。
const SECTION_LABEL_RE =
  /^(宏观新闻|行业新闻|公司新闻|市场新闻|环球市场|全球市场|美股资讯|港股资讯|A股资讯|期货资讯|外汇资讯|债券资讯)$/;

function remarkSectionLabel() {
  return (tree) => {
    const children = tree.children || [];
    if (!children.length) return;
    children.forEach((node) => {
      if (node.type !== 'paragraph') return;
      const raw = mdastText(node).trim();
      if (!raw || raw.length > 12) return;
      if (!SECTION_LABEL_RE.test(raw)) return;
      // 升级为三级标题，挂上 .section-label 类以便样式微调
      node.type = 'heading';
      node.depth = 3;
      node.data = { hProperties: { className: ['section-label'] } };
    });
  };
}

// 仅对微信正文（含我们还原出的内联 HTML：wx-center / wx-emoji / style="color）放开原始
// HTML 渲染，并用白名单 rehype-sanitize 限制标签/属性，防止 XSS。非微信内容保持原行为（不渲染裸 HTML）。
const WX_INLINE_HTML_RE = /wx-center|wx-emoji|style="color:#/i;
const wxSanitizeSchema = {
  ...defaultSchema,
  tagNames: [
    ...(defaultSchema.tagNames || []),
    'span', 'div', 'font', 'section', 'figure', 'figcaption', 'center',
  ],
  // 显式限制链接协议，确保 javascript:/vbscript: 等危险协议被拒绝（即使覆盖 defaultSchema 的 a 属性也不漏）
  allowedSchemes: ['http', 'https', 'mailto', 'tel'],
  attributes: {
    ...defaultSchema.attributes,
    // style 放开给排版标签，恢复公众号原始对齐/颜色/字重等样式（后端 _clean_style 已白名单清洗）
    span: ['style', 'className'],
    div: ['style', 'className'],
    font: ['style', 'color', 'className'],
    section: ['style', 'className'],
    p: ['style', 'className'],
    figure: ['style', 'className'],
    figcaption: ['style', 'className'],
    strong: ['style', 'className'],
    b: ['style', 'className'],
    em: ['style', 'className'],
    img: ['src', 'alt', 'className', 'width', 'height', 'referrerpolicy', 'style'],
    a: ['href', 'target', 'rel', 'className', 'style'],
  },
};

// 与后端 wechat_html 同源：强/弱结束语触发词（全纳入）
const WX_STRONG_ENDING_MARKERS = [
  '推荐视频', '推荐阅读', '往期回顾', '相关阅读', '阅读原文', '延伸阅读',
  '点赞', '在看', '分享', '收藏', '二维码', '扫码关注', '关注我们',
  '长按识别', '原标题', '刊载', '免责声明', '责任编辑', '特别声明', '版权声明',
  '转载请注明', '转载声明', '识别二维码', '觉得好看', '好看，请点这里', '请点这里',
  '值班编辑', '图片编辑', '微信编辑', '本期编辑',
  '综合来源',
];
const WX_WEAK_ENDING_MARKERS = [
  '来源', '编辑', '责编', '校对', '作者', '出品', '声明',
  '撰文', '供稿', '监制', '题图', '头图',
];
// 文末候选块最大长度：覆盖"综合来源：…"等长文末行，同时排除长正文段
const WX_FOOTER_MAX_LEN = 80;

function wxIsEndingText(text) {
  if (!text) return false;
  // 强结束语：不受长度限制（几乎只出现在文末）
  for (const m of WX_STRONG_ENDING_MARKERS) {
    if (text === m || text.startsWith(m)) return true;
  }
  // 弱结束语：限制短块，避免正文长段落误判
  if ([...text].length > WX_FOOTER_MAX_LEN) return false;
  for (const m of WX_WEAK_ENDING_MARKERS) {
    if (text === m || text.startsWith(m)) return true;
  }
  return false;
}

function wxIsWeakEndingText(text) {
  if (!text) return false;
  if ([...text].length > WX_FOOTER_MAX_LEN) return false;
  for (const m of WX_WEAK_ENDING_MARKERS) {
    if (text === m || text.startsWith(m)) return true;
  }
  return false;
}

// 记者署名正则：与后端 _REPORTER_SIGNATURE_RE 同源，匹配「半月谈记者：杨思琪」这类文末签名
const WX_REPORTER_SIGNATURE_RE = /^[^\n]{0,20}记者\s*[：:]\s*[一-龥·\s]{2,10}\s*$/;
function wxIsSignatureFooter(text) {
  return !!text && WX_REPORTER_SIGNATURE_RE.test(text);
}

// 处理「签名 span 与 banner section 共处同一外层 section」的嵌套结构：
// 反向找最后一个匹配签名的块作为签名 wrapper，移除其签名之后的同级内容 / 同级后续兄弟块。
// 后端 sanitize_keep_style → truncate_wechat_ending 已处理此场景，前端兜底以兼容
// 直接落到 content_html 的边界（例如 RSS 路径返回原始 HTML）。
function wxStripSignatureFooter(doc) {
  const blockTags = WX_BLOCK_TAGS.split(',');
  const allBlocks = Array.from(doc.body.querySelectorAll(blockTags.join(',')));
  for (let i = allBlocks.length - 1; i >= 0; i -= 1) {
    const block = allBlocks[i];
    const text = (block.textContent || '').trim();
    if (!wxIsSignatureFooter(text)) continue;
    const children = Array.from(block.children);
    let sigIdx = -1;
    for (let j = children.length - 1; j >= 0; j -= 1) {
      const c = children[j];
      const ct = (c.textContent || '').trim();
      if (ct && wxIsSignatureFooter(ct)) { sigIdx = j; break; }
    }
    if (sigIdx < 0) continue;
    let removed = false;
    for (let k = sigIdx + 1; k < children.length; k += 1) {
      const c = children[k];
      if (c.parentNode) { c.parentNode.removeChild(c); removed = true; }
    }
    if (!removed) return false; // 命中块没有真正可移除的元素（仅空白文本），整个 wrapper 不成立
    // 兜底：移除签名块在 DOM 中同级后续兄弟块
    const parent = block.parentNode;
    if (parent) {
      const sibs = Array.from(parent.children);
      const idx = sibs.indexOf(block);
      if (idx >= 0) {
        for (let k = idx + 1; k < sibs.length; k += 1) {
          const s = sibs[k];
          if (s.parentNode) s.parentNode.removeChild(s);
        }
      }
    }
    return true;
  }
  return false;
}

// 前端兜底截断：与后端 wechat_html 同源（锚点 + 位置守卫 + 向前扩展 + 移除到文末
// + 文末/文首纯图片广告清扫）。锚点=从文末向前最近的结束语标记块；弱结束语锚点须落在
// 文档后段才截断（防正文误伤）；向前吸收其前的连续文末块（综合来源/编辑等）；移除锚点
// 到文末全部块（覆盖其后广告/引导等尾部）。仅取叶子块（不含其它块级标签），兼容文末块
// 文本嵌套在 <span> 内，并避免外层容器干扰索引。
const WX_BLOCK_TAGS = 'p,div,section,blockquote,li,h1,h2,h3,h4,h5,h6,article,header,footer,aside,main';
const WX_BLOCK_TAG_ARR = WX_BLOCK_TAGS.split(',');

// 文末清扫判据：纯图片广告块或空块（无文字无图片，如 `<p><span><br/></span></p>` 尾部
// 占位结构）。空块也必须纳入移除，否则尾部以空块结尾时，从文末向前清扫会在第一个空块处
// 提前 break，导致其前真正的图片广告 banner 漏清（与后端 _is_trailing_removable 同源）。
function wxIsTrailingRemovable(block) {
  if (!block) return false;
  if ((block.textContent || '').trim()) return false;
  return true; // 空块或仅图片块均视为可移除的尾部垃圾
}

// 从文末向前移除「仅含图片、无文字」的尾部广告块/空占位块，直到遇到含文字正文块
// （与后端 _strip_trailing_image_banners 同源）。仅清文末连续图片广告 banner；文中插图
// 前后均有正文，不会被扫到尾部。fromIndex 提供时，尾部清扫被限定在 [fromIndex, 末尾]
// 范围内（含 fromIndex 自身），不再越过它向前误删其前的正文图（如锚点前紧贴的表格图）。
function wxStripTrailingImageBanners(doc, fromIndex) {
  const allBlocks = Array.from(doc.body.querySelectorAll(WX_BLOCK_TAGS));
  const blocks = allBlocks.filter((b) => !b.querySelector(WX_BLOCK_TAGS));
  const n = blocks.length;
  const start = fromIndex == null ? 0 : Math.max(0, Math.min(fromIndex, n - 1));
  for (let i = n - 1; i >= start; i -= 1) {
    if (wxIsTrailingRemovable(blocks[i])) {
      blocks[i].remove();
    } else {
      break; // 遇到含文字块即停止，其前的插图属正文上下文，保留
    }
  }
}

// 移除文档开头的连续纯图片广告块/空占位块，遇到第一个含文字块即停止（与后端
// _strip_leading_image_banners 同源）。仅清文章最开头广告图，避免误删文中插图。
function wxStripLeadingImageBanners(doc) {
  const allBlocks = Array.from(doc.body.querySelectorAll(WX_BLOCK_TAGS));
  const blocks = allBlocks.filter((b) => !b.querySelector(WX_BLOCK_TAGS));
  const n = blocks.length;
  for (let i = 0; i < n; i += 1) {
    if (wxIsTrailingRemovable(blocks[i])) {
      blocks[i].remove();
    } else {
      break;
    }
  }
}

// 移除紧贴文末、未被块级标签包裹的裸露 <img>（广告图常直接挂在容器下，与后端
// _strip_trailing_bare_imgs 同源）。向最内层内容末尾递归，命中裸露 img/空白则移除，
// 直到遇到含文字节点为止，避免误删正文。
function wxStripTrailingBareImgs(doc) {
  let node = doc.body;
  while (node) {
    const kids = Array.from(node.childNodes);
    if (!kids.length) break;
    const last = kids[kids.length - 1];
    if (last.nodeType === 1 && last.tagName === 'IMG') {
      last.remove();
    } else if (last.nodeType === 3) {
      if (last.textContent.trim()) break;
      last.remove(); // 纯空白文本节点，移除后继续向前看
    } else if (last.nodeType === 1) {
      const inner = Array.from(last.childNodes);
      if (inner.length) {
        node = last; // 向最内层末尾递归（处理外层 div 包裹裸露 img 的情形）
        continue;
      }
      break;
    } else {
      break;
    }
  }
}

// 移除锚点 blockIdx 之后、下一个含文字正文块之前的所有图片块（与后端
// _strip_images_between_ending_and_body 同源），用于异常布局守卫。
function wxStripImagesBetweenEndingAndBody(blocks, blockIdx) {
  for (let i = blockIdx + 1; i < blocks.length; i += 1) {
    const blk = blocks[i];
    if ((blk.textContent || '').trim()) break; // 遇到下一个正文块，停止
    if (blk.querySelector('img,figure,video') || !(blk.textContent || '').trim()) {
      blk.remove();
    }
  }
}

function truncateWechatEnding(html) {
  if (!html) return html;
  try {
    const doc = new DOMParser().parseFromString(html, 'text/html');
    // 先尝试签名嵌套结构（半月谈记者：杨思琪 这类）
    wxStripSignatureFooter(doc);
    const allBlocks = Array.from(doc.body.querySelectorAll(WX_BLOCK_TAGS));
    const blocks = allBlocks.filter((b) => !b.querySelector(WX_BLOCK_TAGS));
    const n = blocks.length;
    let mIdx = -1;
    for (let i = n - 1; i >= 0; i -= 1) {
      if (wxIsEndingText((blocks[i].textContent || '').trim())) { mIdx = i; break; }
    }
    if (mIdx < 0) {
      // 无结束语锚点：仍尝试清理纯图片广告 banner（前导/尾部），使无署名/无来源行的
      // 文章也能去掉首尾品牌图广告（与后端 1c 兜底同源）。
      wxStripTrailingImageBanners(doc);
      wxStripTrailingBareImgs(doc);
      wxStripLeadingImageBanners(doc);
      return doc.body.innerHTML;
    }
    // 位置守卫：弱结束语锚点必须落在文档后段，否则视为正文内引用，不截断
    if (wxIsWeakEndingText((blocks[mIdx].textContent || '').trim()) && mIdx < n / 2) {
      // 但弱结束语锚点偏前、其后无正文（仅图片广告）时仍清扫尾部图片 banner
      const tailTextBlocks = blocks
        .slice(mIdx + 1)
        .filter((b) => (b.textContent || '').trim()).length;
      if (tailTextBlocks < 1) {
        wxStripTrailingImageBanners(doc);
        wxStripTrailingBareImgs(doc);
        wxStripLeadingImageBanners(doc);
      }
      return doc.body.innerHTML;
    }
    // 异常布局守卫：锚点之后仍存在大量含文字正文块（如新闻早班车「要闻」排在广告后），
    // 说明结束语非真正文末，硬截断会误删正文。放弃行截断，仅清扫广告图片 banner。
    const tailTextBlocks = blocks
      .slice(mIdx + 1)
      .filter((b) => (b.textContent || '').trim()).length;
    if (tailTextBlocks >= 3) {
      wxStripImagesBetweenEndingAndBody(blocks, mIdx);
      wxStripTrailingImageBanners(doc);
      wxStripTrailingBareImgs(doc);
      wxStripLeadingImageBanners(doc);
      return doc.body.innerHTML;
    }
    let cut = mIdx;
    for (let i = mIdx - 1; i >= 0; i -= 1) {
      const t = (blocks[i].textContent || '').trim();
      // 媒体守卫：含图片/图表/视频的块（如正文表格图）即使无文字，也视为正文，立即停止
      const hasMedia = blocks[i].querySelector('img, figure, video, iframe, embed');
      if (wxIsEndingText(t) || (!t && !hasMedia)) cut = i; else break;
    }
    // 6) 先在 decompose 前以 fromIndex=mIdx+1 限定只清锚点之后的尾部广告，绝不越过 mIdx
    //    向前误删其前的正文配图（如紧贴标题的表格图）；并清 m 之后裸露 img（与后端 6b 同源）。
    wxStripTrailingImageBanners(doc, mIdx + 1);
    wxStripTrailingBareImgs(doc);
    // 6b) 逆序分解 cut..末尾
    for (let i = cut; i < n; i += 1) blocks[i].remove();
    // 6c) 锚点之前若紧跟连续纯图片广告块（广告在正文前场景），一并上溯移除。
    wxStripLeadingImageBanners(doc);
    return doc.body.innerHTML;
  } catch {
    return html;
  }
}

const CustomMarkdownRenderer = memo(({ content, onImageClick, allowHtml }) => {
  const htmlEnabled = allowHtml || (typeof content === 'string' && WX_INLINE_HTML_RE.test(content));
  const rehypePlugins = htmlEnabled
    ? [rehypeRaw, [rehypeSanitize, wxSanitizeSchema]]
    : [];
  const renderImage = ({ node, ...props }) => {
    const rawSrc = props.src || '';
    // 空图（无 src 的微信占位图）直接不渲染，避免裂图
    if (!rawSrc) return null;
    const isWx = /mmbiz\.(qpic|qlogo)\.cn|wx\.qlogo\.cn|mp\.weixin\.qq\.com|weixin\.qq\.com|res\.wx\.qq\.com/i.test(rawSrc);
    const src = isWx ? `/api/wechat/proxy-image?url=${encodeURIComponent(rawSrc)}` : rawSrc;
    // 表情：内联渲染（与字号对齐），不走块级 figure；同样走代理 + no-referrer 避免防盗链
    if ((props.className || '').includes('wx-emoji')) {
      return <img className="wx-emoji" src={src} alt={props.alt || ''} referrerPolicy="no-referrer" />;
    }
    return (
      <figure className="md-img">
        <OptimizedImage key={src} src={src} alt={props.alt} onImageClick={onImageClick} />
        {props.alt ? <figcaption>{props.alt}</figcaption> : null}
      </figure>
    );
  };

  // 仅含图片的段落去掉 <p> 包裹，使图片（figure）成为直接子节点：
  // 既避免 <p><figure> 非法嵌套（figure 不属于 <p> 的合法内容模型），
  // 也便于 remarkGallery 已聚合的画廊内图直接排布。
  // 注意用「全部为图片」而非「仅单张」，以兼容同段多图（未空行分隔）的情形。
  const renderParagraph = ({ node, children, ...props }) => {
    const kids = node?.children || [];
    const allImages =
      kids.length > 0 &&
      kids.every((k) => k?.type === 'image' || k?.tagName === 'img');
    if (allImages) return <>{children}</>;
    return <p {...props}>{children}</p>;
  };

  const renderLink = ({ node, href, children, ...props }) => {
    const videoExtensions = ['.mp4', '.webm', '.ogg', '.mov'];
    const videoPlatforms = ['youtube.com', 'youtu.be', 'vimeo.com', 'bilibili.com'];
    const isVideoLink =
      videoExtensions.some((ext) => href?.toLowerCase().includes(ext)) ||
      videoPlatforms.some((platform) => href?.toLowerCase().includes(platform));

    if (isVideoLink && href) {
      return <VideoPlayer key={href} url={href} title={typeof children === 'string' ? children : '视频'} style={{ margin: '16px 0' }} />;
    }

    return (
      <a key={href} href={href} target="_blank" rel="noopener noreferrer" {...props}>
        {children}
      </a>
    );
  };

  return (
    <ReactMarkdown
      remarkPlugins={[remarkGfm, remarkGallery, remarkMetaMerge, remarkSectionLabel]}
      rehypePlugins={rehypePlugins}
      components={{ img: renderImage, a: renderLink, p: renderParagraph }}
    >
      {content}
    </ReactMarkdown>
  );
});

const ArticleDetail = () => {
  const theme = useTheme();
  const { id } = useParams();
  const navigate = useNavigate();
  const [searchParams] = useSearchParams();
  const sourceDate = searchParams.get('_source_date') || searchParams.get('date');
  const rawId = decodeURIComponent(id || '');
  const isWechat = rawId.startsWith('wechat-');
  const realWechatId = isWechat ? rawId.slice('wechat-'.length) : null;
  const isRss = rawId.startsWith('rss-');
  const realRssId = isRss ? rawId.slice('rss-'.length) : null;
  const [article, setArticle] = useState(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState(null);
  const [refetching, setRefetching] = useState(false);
  const [favoriteModalVisible, setFavoriteModalVisible] = useState(false);
  const [notYetCrawled, setNotYetCrawled] = useState(false);
  const { addFavorite, addClip, removeFavorite, restoreFavorite, isFavorite, favorites } = useFavorites();
  const toast = useToast();
  const { ensureTab, updateTab } = useReadingTabs();
  const [scrollProgress, setScrollProgress] = useState(0);
  const [lightboxSrc, setLightboxSrc] = useState(null);
  const proseRef = useRef(null);
  const [clipModalOpen, setClipModalOpen] = useState(false);
  const [clipExcerpt, setClipExcerpt] = useState('');
  const [floatBtn, setFloatBtn] = useState(null); // { text, top, left }
  const [snack, setSnack] = useState(null); // 删除撤销：{ clip, index }
  const [drawerOpen, setDrawerOpen] = useState(false); // 窄屏素材抽屉

  // 灯箱打开时清除选区浮动按钮，避免遮挡预览
  useEffect(() => {
    if (lightboxSrc) setFloatBtn(null);
  }, [lightboxSrc]);

  useEffect(() => {
    const onScroll = () => {
      const el = document.documentElement;
      const height = el.scrollHeight - el.clientHeight;
      setScrollProgress(height > 0 ? Math.min(100, (el.scrollTop / height) * 100) : 0);
    };
    window.addEventListener('scroll', onScroll, { passive: true });
    onScroll();
    return () => window.removeEventListener('scroll', onScroll);
  }, []);

  useEffect(() => {
    if (id) {
      fetchArticle();
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [id, sourceDate]);

  // 进入文章即登记/激活一个阅读标签（直接通过 URL 打开未登记时补登）
  useEffect(() => {
    if (rawId) ensureTab({ id: rawId });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [rawId]);

  // 文章加载完成后补全标签标题与平台
  useEffect(() => {
    if (!rawId || !article) return;
    const t = article?.title_snapshot || article?.extracted_title || '内容详情';
    updateTab(rawId, { title: t, platform: platformName });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [rawId, article]);

  const fetchArticle = async () => {
    setLoading(true);
    setError(null);
    try {
      const urlNorm = decodeURIComponent(id);
      if (isWechat && realWechatId) {
        const response = await getWechatArticleDetail(realWechatId);
        if (response?.success && response.data) {
          // 补平台标识：具体公众号名称随收藏一起保存，解决收藏显示不清的问题。
          setArticle({
            ...response.data,
            platform_id: 'wechat',
            platform_name: response.data.mp_name || '微信公众号',
          });
          setNotYetCrawled(!response.data.has_content);
          setError(null);
        } else if (response?.success && !response.data) {
          setNotYetCrawled(true);
          setError(response.message || '文章不存在');
          setArticle(null);
        } else {
          setError(response?.message || '获取文章详情失败');
          setNotYetCrawled(false);
        }
        return;
      }
      if (isRss && realRssId) {
        const response = await getRssArticleDetail(realRssId);
        const data = response?.data?.article || response?.article;
        if (data) {
          setArticle({
            markdown: data.content,
            title_snapshot: data.title,
            extracted_title: data.title,
            url_norm: data.url,
            platform_id: 'rss',
            platform_name: data.feed_name || 'RSS', // 具体订阅源名称，随收藏一起保存以显示来源
            status: data.crawl_status,
            fetched_at: data.created_at,
            error: data.crawl_error,
          });
          setNotYetCrawled(!data.content);
          setError(null);
        } else {
          setNotYetCrawled(true);
          setError('文章不存在');
          setArticle(null);
        }
        return;
      }
      const params = {};
      if (sourceDate) params.date = sourceDate;
      const response = await getArticleById(urlNorm, params);
      if (response?.success && response.data) {
        setArticle(response.data);
        setNotYetCrawled(false);
        setError(null);
      } else if (response?.success && !response.data && response.message) {
        setNotYetCrawled(true);
        setError(response.message);
        setArticle(null);
      } else if (response?.data) {
        setArticle(response.data);
        setNotYetCrawled(false);
      } else {
        setError(response?.message || '获取文章详情失败');
        setNotYetCrawled(false);
      }
    } catch (err) {
      // 404（文章不存在/未抓取）视为可预期业务态，展示友好空态而非原始报错。
      const status = err?.response?.status;
      if (status === 404) {
        setNotYetCrawled(true);
        setError(err?.response?.data?.detail || '文章不存在或已失效');
      } else {
        setError(err?.message || '获取文章详情失败');
      }
      setArticle(null);
    } finally {
      setLoading(false);
    }
  };

  const handleRefetch = async () => {
    setRefetching(true);
    setError(null);
    try {
      const urlNorm = decodeURIComponent(id);
      const response = await refetchArticle(urlNorm);
      if (response?.success) {
        toast.success('重新抓取任务已启动！');
        setTimeout(() => fetchArticle(), 2000);
      }
    } catch (err) {
      toast.error('重新抓取失败：' + (err.message || '未知错误'));
      setError(err.message || '重新抓取失败');
    } finally {
      setRefetching(false);
    }
  };

  const handleWechatCrawl = async () => {
    if (!realWechatId) return;
    setRefetching(true);
    setError(null);
    try {
      const response = await fetchWechatArticleContent(realWechatId);
      if (response?.success && response.data?.has_content) {
        toast.success('正文抓取完成！');
        fetchArticle();
      } else {
        toast.error('抓取失败：' + (response?.data?.error || response?.message || '未知错误'));
      }
    } catch (err) {
      toast.error('抓取失败：' + (err.message || '未知错误'));
    } finally {
      setRefetching(false);
    }
  };

  const handleRssCrawl = async () => {
    if (!realRssId) return;
    setRefetching(true);
    setError(null);
    try {
      await triggerRssSync();
      toast.success('已触发全局 RSS 同步，稍后刷新即可查看正文');
      setTimeout(() => fetchArticle(), 3000);
    } catch (err) {
      toast.error('触发同步失败：' + (err.message || '未知错误'));
    } finally {
      setRefetching(false);
    }
  };

  const crawlHandler = isWechat ? handleWechatCrawl : (isRss ? handleRssCrawl : handleRefetch);

  // 返回：优先回到上一页历史（如从智能助手页点文章进来，则返回智能助手页并还原其状态）；
  // 若当前页是入口页（无历史可退），则回退到文章对应的来源榜单页面。
  const handleBack = () => {
    if (window.history.length > 1) {
      navigate(-1);
      return;
    }
    if (isRss) {
      navigate('/rss-content');
    } else if (isWechat) {
      navigate('/wechat');
    } else {
      navigate('/');
    }
  };

  const favoriteId = article?.id || article?.url_norm || article?.url;
  const favorited = isFavorite(favoriteId);

  const handleFavoriteClick = () => {
    if (favorited) {
      removeFavorite(favoriteId);
    } else {
      setFavoriteModalVisible(true);
    }
  };

  const handleConfirmFavorite = (tags, remark) => {
    if (article) {
      addFavorite(article, tags, remark);
    }
    setFavoriteModalVisible(false);
  };

  // 正文中选中文字 → 浮动「收藏此段」按钮
  const handleSelection = () => {
    const sel = window.getSelection();
    const text = sel ? sel.toString().trim() : '';
    if (!sel || text.length < 4) {
      setFloatBtn(null);
      return;
    }
    const range = sel.getRangeAt(0);
    const rect = range.getBoundingClientRect();
    setFloatBtn({
      text,
      top: Math.max(rect.top - 44, 8),
      left: rect.left + rect.width / 2,
    });
  };

  const openClipModal = () => {
    if (!floatBtn) return;
    setClipExcerpt(floatBtn.text);
    setClipModalOpen(true);
    setFloatBtn(null);
    window.getSelection()?.removeAllRanges();
  };

  const handleClipConfirm = (tags, remark) => {
    addClip({
      sourceUrl: articleUrl,
      sourceTitle: articleTitle,
      excerpt: clipExcerpt,
      tags,
      remark,
    });
    setClipModalOpen(false);
    setClipExcerpt('');
  };

  // 点击素材 → 在正文中定位并高亮对应段落（复用 excerpt 作为锚点文本，无需存储偏移）
  const locateClipInArticle = (clip) => {
    const container = proseRef.current;
    const text = clip?.excerpt;
    if (!container || !text) return;
    // 归一化：去零宽/控制字符 + 压缩空白，避免与渲染后的文本节点拼接不一致
    const norm = (s) =>
      (s || '')
        .replace(/[\u200b\u200e\u200f\u00ad\u2060\ufeff]/g, '')
        .replace(/\s+/g, ' ')
        .trim();
    const needle = norm(text);
    if (!needle) return;
    const walker = document.createTreeWalker(container, NodeFilter.SHOW_TEXT);
    const nodes = [];
    const starts = []; // 每个文本节点在「归一化全文」中的起始偏移
    let node;
    let full = '';
    while ((node = walker.nextNode())) {
      const val = node.nodeValue || '';
      starts.push(full.length);
      full += norm(val) + ' '; // 节点间补一个空格，近似还原段落分隔
      nodes.push(node);
    }
    // 1) 整段匹配；2) 中文/无空格场景下滑动窗口兜底（容忍首尾个别字符差异）
    let idx = full.indexOf(needle);
    if (idx < 0) {
      const w = Math.max(6, Math.floor(needle.length / 2));
      for (let s = 0; s + w <= needle.length; s++) {
        const i = full.indexOf(needle.slice(s, s + w));
        if (i >= 0) { idx = i; break; }
      }
    }
    if (idx < 0) {
      if (toast?.error) toast.error('未在正文中找到该片段');
      return;
    }
    // 命中所在的文本节点
    let target = nodes[nodes.length - 1];
    for (let i = 0; i < nodes.length; i++) {
      const start = starts[i];
      const end = i + 1 < starts.length ? starts[i + 1] : full.length;
      if (idx >= start && idx < end) { target = nodes[i]; break; }
    }
    // 向上找最近的块级祖先作为高亮/滚动目标
    let el = target?.parentElement;
    while (
      el &&
      el !== container &&
      !/^(P|H[1-6]|LI|BLOCKQUOTE|TD|PRE|DIV)$/.test(el.tagName)
    ) {
      el = el.parentElement;
    }
    if (!el) return;
    el.scrollIntoView({ behavior: 'smooth', block: 'center' });
    el.classList.add('clip-locate-hl');
    setDrawerOpen(false); // 窄屏定位后收起抽屉，便于看正文
    window.setTimeout(() => el.classList.remove('clip-locate-hl'), 2200);
  };

  // 删除素材 + 5s 内可撤销（按删除前索引精确还原）
  const handleDeleteClip = (clip) => {
    const index = favorites.findIndex((f) => f.id === clip.id);
    removeFavorite(clip.id);
    setSnack({ clip, index });
  };

  const handleUndoDelete = () => {
    if (snack) restoreFavorite(snack.clip, snack.index);
    setSnack(null);
  };

  const articleTitle = article?.title_snapshot || article?.extracted_title || '内容详情';
  // 微信优先渲染热点平台保真结果 content_html（保留 color/居中/加粗），并对全文做兜底截断；
  // 截断后为空（极端情况）则回退 markdown，避免空白态
  const articleContent = isWechat && article?.content_html
    ? (truncateWechatEnding(article.content_html) || article?.markdown || '')
    : (article?.markdown || '');
  const articleUrl = article?.url_norm;
  // 来源展示优先用具体名称（如公众号名/订阅源名），回退到平台中文名或原始 ID。
  const platformName =
    article?.platform_name ||
    PLATFORM_LABELS[(article?.platform_id || '').toLowerCase()] ||
    article?.platform_id;

  // 正文渲染后执行排版增强（CJK 首行缩进 + 相邻多图画廊），内容变化时重跑
  useLayoutEffect(() => {
    const el = proseRef.current;
    if (articleContent && el) {
      el.dataset.proseEnhanced = 'false';
      enhanceProse(el);
    }
  }, [articleContent]);

  return (
    <div className="article-detail-page">
      <Box
        sx={{
          position: 'fixed', top: 0, left: 0, height: 3, width: `${scrollProgress}%`, zIndex: 1000,
          background: `linear-gradient(90deg, ${theme.palette.primary.main}, ${theme.brand?.cta?.main || '#C2683F'})`,
          transition: 'width .1s ease-out',
        }}
      />
      <PageHeader
        title={articleTitle}
        breadcrumb={
          isRss
            ? [
                { title: 'RSS 内容', href: '/rss-content' },
                { title: article?.platform_name || '内容详情' },
              ]
            : isWechat
              ? [
                  { title: '微信公众号', href: '/wechat' },
                  { title: article?.platform_name || '内容详情' },
                ]
              : [
                  { title: '热榜总览', href: '/' },
                  ...(sourceDate ? [{ title: sourceDate, href: '/' }] : []),
                  { title: '内容详情' },
                ]
        }
        extra={
          <Stack direction="row" spacing={1} flexWrap="wrap" useFlexGap>
            <Button startIcon={<ArrowLeft size={16} />} onClick={handleBack}>
              返回
            </Button>
            {articleUrl && (
              <Button
                startIcon={<ExternalLink size={16} />}
                href={articleUrl}
                target="_blank"
                rel="noopener noreferrer"
              >
                查看原文
              </Button>
            )}
            {false && (
              <Button startIcon={<RefreshCw size={16} />} loading={refetching} onClick={crawlHandler}>
                重新抓取
              </Button>
            )}
            <Button
              variant={favorited ? 'contained' : 'outlined'}
              startIcon={<Heart size={16} fill={favorited ? 'currentColor' : 'none'} />}
              onClick={handleFavoriteClick}
            >
              {favorited ? '已收藏' : '收藏'}
            </Button>
          </Stack>
        }
      />

      {error && (
        notYetCrawled ? (
          <Card sx={{ mb: 2, p: 4, textAlign: 'center' }}>
            <Box sx={{ display: 'flex', flexDirection: 'column', alignItems: 'center', gap: 1 }}>
              <FileText size={48} color="#D9A441" />
              <Typography variant="h3">文章正文尚未抓取</Typography>
              <Box>
                <Typography color="text.secondary">{error}</Typography>
                {sourceDate && (
                  <Typography variant="caption" color="text.secondary" sx={{ display: 'block', mt: 0.5 }}>
                    当前查看日期：{sourceDate}
                    {sourceDate !== new Date().toISOString().split('T')[0] && '（非今日数据，正文可能未被自动采集）'}
                  </Typography>
                )}
              </Box>
              <Stack direction="row" spacing={1} justifyContent="center" sx={{ mt: 1 }}>
                {false && (
                  <Button variant="contained" startIcon={<RefreshCw size={16} />} loading={refetching} onClick={crawlHandler}>
                    立即抓取正文
                  </Button>
                )}
                <Button href={articleUrl || id} target="_blank" rel="noopener noreferrer">
                  查看原文网站
                </Button>
              </Stack>
            </Box>
          </Card>
        ) : (
          <Alert severity="error" sx={{ mb: 2 }} variant="outlined">{error}</Alert>
        )
      )}

      {loading ? (
        <Box sx={{ display: 'flex', justifyContent: 'center', py: 8 }}>
          <CircularProgress />
        </Box>
      ) : article ? (
        <Card variant="outlined" className="detail-card" sx={{ p: { xs: 2, sm: 3 }, mb: 3 }}>
          <Stack direction="row" spacing={1} flexWrap="wrap" useFlexGap sx={{ mb: 2 }}>
            {platformName && (
              <Box component="span" className="platform-chip" sx={{ px: 1, py: 0.25, borderRadius: '999px', bgcolor: 'rgba(200,16,46,0.10)', color: 'primary.main', fontSize: 12, fontWeight: 500 }}>
                {platformName}
              </Box>
            )}
            {article?.status && (
              <Box component="span" sx={{ px: 1, py: 0.25, borderRadius: '999px', bgcolor: article.status === 'success' ? 'rgba(79,138,107,0.12)' : 'rgba(217,164,65,0.12)', color: article.status === 'success' ? 'success.main' : 'warning.main', fontSize: 12, fontWeight: 500 }}>
                {article.status === 'success' ? '已抓取' : article.status}
              </Box>
            )}
            {article?.fetched_at && (
              <Typography variant="caption" color="text.secondary">
                抓取时间：{new Date(article.fetched_at).toLocaleString()}
              </Typography>
            )}
          </Stack>

          {article?.error && (
            <Alert severity="warning" sx={{ mb: 2 }} variant="outlined">
              <Typography component="span" fontWeight={600}>抓取时出现错误</Typography>
              <Box component="span" sx={{ display: 'block', mt: 0.5 }}>{article.error}</Box>
            </Alert>
          )}

          <ArticleAIAnalysis
            urlNorm={isWechat ? realWechatId : decodeURIComponent(id)}
            article={article}
            fetchAnalysisFn={isWechat ? getWechatArticleAnalysis : undefined}
            analyzeFn={isWechat ? analyzeWechatArticle : undefined}
          />

          {articleContent ? (
            <div className="article-detail-layout">
              <aside className="article-clips-rail">
                <ArticleClipsRail
                  sourceUrl={articleUrl}
                  sourceTitle={articleTitle}
                  onLocate={locateClipInArticle}
                  onDelete={handleDeleteClip}
                />
              </aside>
              <article className="markdown-body" ref={proseRef} onMouseUp={handleSelection}>
                <CustomMarkdownRenderer content={articleContent} onImageClick={setLightboxSrc} allowHtml={isWechat} />
              </article>
            </div>
          ) : (
            <Alert severity="info" variant="outlined">
              <Typography component="span" fontWeight={600}>正文尚未抓取</Typography>
              <Box component="span" sx={{ display: 'block', mt: 0.5 }}>正文内容尚未自动采集，可前往原文网站查看</Box>
            </Alert>
          )}
        </Card>
      ) : (
        !loading && <EmptyState title="没有找到这篇文章" description="请确认链接是否正确，或返回热榜重新进入" />
      )}

      <FavoriteModal
        visible={favoriteModalVisible}
        item={article}
        onCancel={() => setFavoriteModalVisible(false)}
        onConfirm={handleConfirmFavorite}
      />

      {/* 选中正文后浮动「收藏此段」按钮（灯箱打开时隐藏，避免遮挡） */}
      {floatBtn && !lightboxSrc && (
        <button
          type="button"
          className="clip-float-btn"
          style={{ top: floatBtn.top, left: floatBtn.left }}
          aria-label="收藏选中的正文片段"
          onMouseDown={(e) => e.preventDefault()}
          onClick={openClipModal}
        >
          <BookmarkPlus size={14} /> 收藏此段
        </button>
      )}

      <ClipModal
        visible={clipModalOpen}
        excerpt={clipExcerpt}
        sourceTitle={articleTitle}
        onCancel={() => setClipModalOpen(false)}
        onConfirm={handleClipConfirm}
      />

      {/* 图片点击放大 Lightbox */}
      <Dialog
        open={!!lightboxSrc}
        onClose={() => setLightboxSrc(null)}
        maxWidth={false}
        PaperProps={{ sx: { background: 'transparent', boxShadow: 'none' } }}
      >
        <DialogContent sx={{ p: 0, overflow: 'hidden' }}>
          <Box
            onClick={() => setLightboxSrc(null)}
            sx={{ position: 'relative', cursor: 'zoom-out', lineHeight: 0 }}
          >
            <IconButton
              aria-label="关闭预览"
              onClick={(e) => {
                e.stopPropagation();
                setLightboxSrc(null);
              }}
              sx={{
                position: 'absolute',
                top: 8,
                right: 8,
                color: '#fff',
                bgcolor: 'rgba(0,0,0,0.45)',
                zIndex: 1,
                '&:hover': { bgcolor: 'rgba(0,0,0,0.65)' },
              }}
            >
              <Close size={20} />
            </IconButton>
            {lightboxSrc && (
              <Box
                component="img"
                src={lightboxSrc}
                alt=""
                sx={{ maxWidth: '90vw', maxHeight: '90vh', borderRadius: 2, display: 'block' }}
              />
            )}
          </Box>
        </DialogContent>
      </Dialog>

      {/* 窄屏素材抽屉入口 + 底部 Drawer（≤1024px 才显示，由 CSS 控制显隐） */}
      <Button
        className="clip-drawer-fab"
        variant="contained"
        startIcon={<BookMarked size={16} />}
        onClick={() => setDrawerOpen(true)}
      >
        {`我的素材${(favorites || []).filter((f) => f.type === 'clip' && f.sourceUrl === articleUrl).length || ''}`}
      </Button>
      <Drawer anchor="bottom" open={drawerOpen} onClose={() => setDrawerOpen(false)}>
        <Box className="clip-drawer-body">
          <Box className="clip-drawer-handle" />
          <ArticleClipsRail
            sourceUrl={articleUrl}
            sourceTitle={articleTitle}
            onLocate={locateClipInArticle}
            onDelete={handleDeleteClip}
          />
        </Box>
      </Drawer>

      {/* 删除素材撤销提示 */}
      <Snackbar
        open={!!snack}
        autoHideDuration={5000}
        onClose={() => setSnack(null)}
        anchorOrigin={{ vertical: 'bottom', horizontal: 'center' }}
        message="已删除素材片段"
        action={
          <Button color="inherit" size="small" onClick={handleUndoDelete}>
            撤销
          </Button>
        }
      />
    </div>
  );
};

export default ArticleDetail;
