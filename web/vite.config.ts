import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';
export default defineConfig({
  plugins: [react()],
  // 8765 为已弃用的历史本地入口；本地热更新代理直接对接唯一入口 8767。
  server: { proxy: { '/api': 'http://127.0.0.1:8767', '/examples': 'http://127.0.0.1:8767' } },
});
