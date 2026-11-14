import react from '@vitejs/plugin-react';
import { defineConfig } from 'vite';

// docker-compose sets VITE_PROXY_TARGET, because inside a container the API is http://api:8000.
const apiTarget = process.env.VITE_PROXY_TARGET ?? 'http://localhost:8000';

export default defineConfig({
  plugins: [react()],
  server: {
    port: 5173,
    proxy: {
      '/api': apiTarget,
      '/media': apiTarget,
    },
    watch: {
      // File change events do not reach containers from a Windows or Mac host.
      usePolling: process.env.VITE_USE_POLLING === 'true',
    },
  },
});
