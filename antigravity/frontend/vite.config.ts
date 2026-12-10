import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'
import tailwindcss from '@tailwindcss/vite'
import { frontendVersions } from './build/frontendVersions.ts'

// https://vite.dev/config/
export default defineConfig({
  define: { __FRONTEND_VERSIONS__: JSON.stringify(frontendVersions()) },
  plugins: [
    react(),
    tailwindcss(),
  ],
  build: {
    // Mol*는 구조 뷰어를 열 때 별도 청크로 불러온다.
    chunkSizeWarningLimit: 3500,
  },
  server: {
    port: 5173,
    proxy: {
      '/api': {
        target: process.env.VITE_API_TARGET || 'http://127.0.0.1:8000',
        changeOrigin: true,
      }
    }
  }
})
