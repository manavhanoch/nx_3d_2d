import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';

// Build goes to frontend/dist, which backend/app.py serves at "/".
export default defineConfig({
  plugins: [react()],
  server: {
    proxy: { '/api': 'http://127.0.0.1:8000' },
  },
  build: { outDir: 'dist', emptyOutDir: true },
});
