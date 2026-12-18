/*
 * MaxKB 智能体浮窗注入脚本（普通同步脚本，由 index.html 在 <head> 内引用）。
 *
 * 关键点：必须是「普通脚本」而非 type="module" / async，确保在 window.load 事件
 * 触发之前就执行并注册 MaxKB embed 脚本的监听。此前在 React 组件中动态注入
 * 时，由于 load 事件可能已过去，导致 embed 脚本内部的
 * `window.addEventListener('load', embedChatbot)` 永不触发，浮窗始终不创建。
 *
 * host / protocol 自适应为当前页面来源，使浮窗始终与平台同源（生产依赖 openresty
 * 将 /chat 前缀反代到本机 8800）。token 为 MaxKB 公开的嵌入令牌，前端可见属正常。
 */
(function () {
  var host = location.host;
  var protocol = (location.protocol || 'http:').replace(':', '').toLowerCase() || 'http';
  var token = '1b65d7339daa0ef2';
  if (!token || !host) return;

  var s = document.createElement('script');
  s.async = false; // 关键：非异步，确保在 load 前完成下载并执行、注册监听
  s.src =
    protocol +
    '://' +
    host +
    '/chat/api/embed?protocol=' +
    encodeURIComponent(protocol) +
    '&host=' +
    encodeURIComponent(host) +
    '&token=' +
    encodeURIComponent(token);
  document.head.appendChild(s);
})();
