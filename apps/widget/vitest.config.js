import { defineConfig } from 'vitest/config';

export default defineConfig({
  test: {
    // jsdom only where a test needs DOM; pure logic (markdown tokenizer,
    // backoff, config resolution) runs faster in the default node env.
    environment: 'node',
    environmentMatchGlobs: [['src/**/*.dom.test.{js,jsx}', 'jsdom']],
    include: ['src/**/*.test.{js,jsx}'],
    restoreMocks: true,
    // Temporary: the first real suites land with the CSS splitter and the
    // markdown tokenizer. Remove this so a broken glob fails loudly.
    passWithNoTests: true,
  },
});
