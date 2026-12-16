import { defineConfig } from 'vite';
import preact from '@preact/preset-vite';
import tailwindcss from '@tailwindcss/vite';

export default defineConfig({
  plugins: [tailwindcss(), preact()],
  build: {
    // Single self-contained IIFE: host pages load one <script> and nothing else.
    cssCodeSplit: false,
    lib: {
      entry: 'src/widget-element.jsx',
      name: 'SupportWidget',
      formats: ['iife'],
      fileName: () => 'widget.js',
    },
  },
});
