/// <reference types="vitest" />
import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';
import tailwindcss from '@tailwindcss/vite';

export default defineConfig({
  plugins: [react(), tailwindcss()],
  // Relative asset links: index.html's <base href> (set by the server to the
  // URL base) decides where they resolve, so one build serves any sub-path.
  base: './',
  server: {
    port: 5173,
    proxy: {
      '/api': 'http://localhost:8000',
    },
  },
  build: {
    outDir: '../backend/bindarr/static',
    emptyOutDir: true,
  },
  // Vitest reads `test` natively from vite.config; keeping it here
  // means there's one config file rather than a separate vitest.config
  // that has to mirror plugin/alias decisions.
  test: {
    environment: 'happy-dom',
    globals: true,
    setupFiles: ['./src/test-setup.js'],
    // Keep test files alongside the source they cover so they can
    // import siblings without `../`. Convention: `*.test.{js,jsx}`.
    include: ['src/**/*.test.{js,jsx}'],
    css: false,
  },
});
