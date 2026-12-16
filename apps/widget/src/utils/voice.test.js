import { describe, expect, it } from 'vitest';
import { createResampler, speakableText } from './voice';

describe('createResampler', () => {
  it('turns 48 kHz float audio into a third as many 16-bit samples', () => {
    const resample = createResampler(48000);
    const out = resample(new Float32Array(4800).fill(0.5));
    expect(out).toBeInstanceOf(Int16Array);
    expect(out.length).toBe(1600);
    expect(out[0]).toBe(Math.floor(0.5 * 0x7fff));
  });

  it('loses nothing at chunk edges', () => {
    const resample = createResampler(44100);
    let total = 0;
    for (let i = 0; i < 100; i += 1) total += resample(new Float32Array(441)).length;
    expect(total).toBeGreaterThanOrEqual(15999);
    expect(total).toBeLessThanOrEqual(16000);
  });

  it('clips instead of wrapping around', () => {
    const out = createResampler(16000)(new Float32Array([2, -2, 0]));
    expect([...out]).toEqual([0x7fff, -0x8000, 0]);
  });

  it('copes with a microphone slower than 16 kHz', () => {
    expect(createResampler(8000)(new Float32Array(80)).length).toBe(160);
  });
});

describe('speakableText', () => {
  it('drops markdown markers and keeps the words', () => {
    expect(speakableText('**Card:** active\n* Blocked: no')).toBe('Card: active\nBlocked: no');
  });

  it('stays within the server limit', () => {
    expect(speakableText('a'.repeat(1500))).toHaveLength(1000);
  });
});
