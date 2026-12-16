import js from '@eslint/js';
import globals from 'globals';
import reactHooks from 'eslint-plugin-react-hooks';
import { defineConfig, globalIgnores } from 'eslint/config';

export default defineConfig([
  globalIgnores(['dist', 'test/screenshots']),

  {
    // Widget source. The rules-of-hooks lint applies unchanged to
    // preact/hooks; eslint-plugin-react-refresh was dropped with React, since
    // HMR here goes through @prefresh.
    files: ['src/**/*.{js,jsx}'],
    extends: [js.configs.recommended, reactHooks.configs.flat.recommended],
    languageOptions: {
      ecmaVersion: 'latest',
      globals: globals.browser,
      parserOptions: {
        ecmaFeatures: { jsx: true },
        sourceType: 'module',
      },
    },
    rules: {
      // No varsIgnorePattern for capitalised names: that exemption is what
      // let three unused icon imports sit in App.jsx undetected.
      'no-unused-vars': 'error',
    },
  },

  {
    // Build and verification tooling runs in node, but the Playwright scripts
    // also contain page.evaluate() callbacks that are serialised and run in
    // the browser, so both sets of globals are legitimately in scope.
    files: ['scripts/**/*.{js,mjs}', '*.config.js'],
    extends: [js.configs.recommended],
    languageOptions: {
      ecmaVersion: 'latest',
      globals: { ...globals.node, ...globals.browser },
      parserOptions: { sourceType: 'module' },
    },
  },
]);
