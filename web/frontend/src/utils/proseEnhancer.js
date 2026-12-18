/**
 * proseEnhancer — 与框架无关的纯 DOM 排版后处理工具（轻量、仅做类注入）。
 *
 * 仅负责：
 *   CJK 首行缩进：遍历段落，若首非空字符为中文/日文/韩文，则加 .cjk-indent
 *   （CSS 对其 text-indent:2em），英文段不缩进。
 *
 * 多图画廊聚合已改为在 Markdown 渲染期由 remark 插件（remarkGallery）完成，
 * 以避免手动搬运 React 受管 DOM 节点导致的协调冲突。
 *
 * 用法：在 Markdown 渲染后、浏览器布局前调用一次 enhanceProse(container)。
 * 用 dataset.proseEnhanced 防止重复执行；内容更新时先清零再重跑（幂等）。
 */

// 匹配中日韩（CJK）统一表意文字、平假名、片假名、谚文
const CJK_RE = /[\p{Script=Han}\p{Script=Hiragana}\p{Script=Katakana}\p{Script=Hangul}]/u;

function isCjkChar(ch) {
  return !!ch && CJK_RE.test(ch);
}

function resolveScope(root) {
  if (!root) return null;
  // root 本身即 .markdown-body
  if (root.matches && root.matches('.markdown-body')) return root;
  // 否则在其内部查找
  if (root.querySelector) {
    const found = root.querySelector('.markdown-body');
    if (found) return found;
  }
  // 兜底：当作作用域直接处理
  return root;
}

function applyFirstLineIndent(scope) {
  scope.querySelectorAll('p.cjk-indent').forEach((p) => p.classList.remove('cjk-indent'));
  const paragraphs = scope.querySelectorAll('p');
  paragraphs.forEach((p) => {
    // 引用块（blockquote）内的段落不再首行缩进：引用块已有左边框与内边距，
    // 再叠加 2em 缩进会显得局促，且与引用语义（整块引用）不符
    if (p.closest('blockquote')) return;
    // 居中块（.wx-center）内的段落不缩进，保留原文居中格式
    if (p.closest('.wx-center')) return;
    // 元信息行（记者/编辑/发布时间等）由 remarkMetaMerge 合并/标记为 meta-line，
    // 不强制换行、也不加首行缩进，避免与正文段落混淆
    if (p.classList.contains('meta-line')) return;
    const text = (p.textContent || '').replace(/\s+/g, '');
    if (text && isCjkChar(text[0])) {
      p.classList.add('cjk-indent');
    }
  });
}

/**
 * 对渲染后的正文容器执行排版增强（CJK 首行缩进）。
 * @param {HTMLElement} root 包含 .markdown-body 的容器，或 .markdown-body 自身
 */
export function enhanceProse(root) {
  const scope = resolveScope(root);
  if (!scope) return;

  applyFirstLineIndent(scope);
  scope.dataset.proseEnhanced = 'true';
}

export default enhanceProse;
