import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

export default defineConfig({
  plugins: [react()],
  server: {
    port: 3000,
    // 禁用HTTP缓存，避免缓存问题
    headers: {
      'Cache-Control': 'no-store, no-cache, must-revalidate, proxy-revalidate',
      'Pragma': 'no-cache',
      'Expires': '0'
    },
    // 强制重新加载
    hmr: {
      overlay: true
    },
    proxy: {
      '/api': {
        target: 'http://localhost:8000',
        changeOrigin: true,
        timeout: 600000, // 10分钟超时，用于批量文件上传
        proxyTimeout: 600000,
      }
    }
  },
  // 优化构建配置
  build: {
    // 禁用缓存，确保每次构建都是最新的
    rollupOptions: {
      output: {
        manualChunks: undefined
      }
    }
  },
  // 清除Vite缓存
  clearScreen: false
})

