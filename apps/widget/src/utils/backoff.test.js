import { describe, expect, it } from 'vitest';
import { backoff } from './backoff';

describe('backoff', () => {
  it('doubles up to 30 seconds', () => {
    const top = (attempt) => backoff(attempt, () => 1);
    expect([0, 1, 2, 3, 4, 5, 20].map(top)).toEqual([
      1000, 2000, 4000, 8000, 16000, 30000, 30000,
    ]);
  });

  it('never drops below half the ceiling', () => {
    expect(backoff(0, () => 0)).toBe(500);
    expect(backoff(10, () => 0)).toBe(15000);
  });
});
