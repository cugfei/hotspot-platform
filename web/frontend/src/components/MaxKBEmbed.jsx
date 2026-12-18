// 浮窗脚本注入已迁移至 index.html 的 <head>（在 window.load 前静态注入，
// 避免此前 React 动态注入时 load 事件已过导致浮窗不创建的问题）。
// 本组件保留为空壳，仅为了不破坏 AppShell 对 <MaxKBEmbed /> 的引用。
export default function MaxKBEmbed() {
  return null;
}
