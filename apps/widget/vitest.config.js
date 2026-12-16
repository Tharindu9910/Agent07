import { defineConfig } from 'vitest/config';

export default defineConfig({
  test: {
    // jsdom only where a test needs DOM; pure logic (markdown tokenizer,
    // backoff, config resolution) runs faster in the default node env.
    environment: 'node',
    environmentMatchGlobs: [['src/**/*.dom.test.{js,jsx}', 'jsdom']],
    include: ['src/**/*.test.{js,jsx}'],
    restoreMocks: true,
  },
});
