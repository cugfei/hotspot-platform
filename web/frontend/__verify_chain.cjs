const { unified } = require('unified');
const remarkParse = require('remark-parse');
const remarkGfm = require('remark-gfm');
const remarkRehype = require('remark-rehype');
const rehypeRaw = require('rehype-raw');
const rehypeSanitize = require('rehype-sanitize');

const { defaultSchema } = rehypeSanitize;
const wxSanitizeSchema = {
  ...defaultSchema,
  tagNames: [
    ...(defaultSchema.tagNames || []),
    'span', 'div', 'font', 'section', 'figure', 'figcaption', 'center',
  ],
  allowedSchemes: ['http', 'https', 'mailto', 'tel'],
  attributes: {
    ...defaultSchema.attributes,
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

const html = `<section style="text-align: center; line-height: 2em; margin-bottom: 0px;"><span style="letter-spacing: 1px; color: rgb(0, 122, 170); font-weight: bold;">7种根茎类蔬菜的养生吃法</span></section><section style="text-align: center; margin-bottom: 0px; line-height: 2em;"><img src="https://mmbiz.qpic.cn/mmbiz_png/TABLE_IMG/640?wx_fmt=png" style="width: 100%;" referrerpolicy="no-referrer"/></section>`;

function walk(n, cb) {
  if (!n) return;
  if (n.type === 'element') cb(n);
  (n.children || []).forEach((c) => walk(c, cb));
}

(async () => {
  const file = await unified()
    .use(remarkParse)
    .use(remarkGfm)
    .use(remarkRehype, { allowDangerousHtml: true })
    .use(rehypeRaw)
    .use(rehypeSanitize, wxSanitizeSchema)
    .process(html);
  const tree = file;
  let sectionCount = 0;
  let centerKept = false;
  let tableImgKept = false;
  walk(tree, (n) => {
    if (n.tagName === 'section') {
      sectionCount += 1;
      if (n.properties && n.properties.style && n.properties.style.includes('text-align: center')) {
        centerKept = true;
      }
    }
    if (n.tagName === 'img' && n.properties && n.properties.src && n.properties.src.includes('TABLE_IMG')) {
      tableImgKept = true;
    }
  });
  console.log('section 节点数:', sectionCount);
  console.log('居中 style 保留:', centerKept);
  console.log('表格图保留:', tableImgKept);
})();
