import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';

export default defineConfig({
  plugins: [react()],
  server: {
    host: '0.0.0.0',
    allowedHosts: ['hotplat.isxrtv.cn', '.isxrtv.cn'],
    proxy: {
      '/api': {
        target: 'http://localhost:8000',
        changeOrigin: true,
        // 智能助手流式(SSE)保活：关闭缓冲 + 延长超时，避免长静默被掐断
        timeout: 300000,
        proxyTimeout: 300000,
        configure: (proxy) => {
          proxy.on('proxyReq', (proxyReq) => {
            proxyReq.setHeader('X-Accel-Buffering', 'no');
          });
        },
      },
      // RSS 独立控制台（构建后由后端 8000 托管在 /rss），dev 下代理到后端
      '/rss': {
        target: 'http://localhost:8000',
        changeOrigin: true,
      },
    },
    watch: {
      usePolling: true,
      interval: 100,
    },
  },
});
