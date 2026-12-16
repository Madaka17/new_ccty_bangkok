// PROTOTYPE, throwaway: builds the app plus prototype.html. npx vite build --config vite.prototype.js --outDir <folder>
import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';
import tailwindcss from '@tailwindcss/vite';

export default defineConfig({
  plugins: [react(), tailwindcss()],
  build: { rollupOptions: { input: ['index.html', 'prototype.html'] } },
});
