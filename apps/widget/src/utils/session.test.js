import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { createSession } from './session';

const reply = (token, expiresIn = 600) => ({
  data: { access_token: token, expires_in: expiresIn },
});
const failure = (status) => Object.assign(new Error(`status ${status}`), { status });

// 600 s lifetime minus the 60 s margin.
const RENEW_MS = 540000;

let issue;
let refresh;
let onNewSession;
let session;

beforeEach(() => {
  vi.useFakeTimers();
  issue = vi.fn().mockResolvedValueOnce(reply('first')).mockResolvedValue(reply('second-session'));
  refresh = vi.fn().mockResolvedValue(reply('refreshed'));
  onNewSession = vi.fn();
  session = createSession({ issue, refresh, onNewSession });
});

afterEach(() => {
  session.stop();
  vi.useRealTimers();
});

// Moves the clock without running timers, like a laptop waking from sleep.
const sleep = (ms) => vi.setSystemTime(Date.now() + ms);

describe('session', () => {
  it('issues once and reuses a fresh token', async () => {
    expect(await session.getToken()).toBe('first');
    expect(await session.getToken()).toBe('first');
    expect(issue).toHaveBeenCalledTimes(1);
    expect(refresh).not.toHaveBeenCalled();
    expect(onNewSession).not.toHaveBeenCalled();
  });

  it('shares one refresh between callers', async () => {
    await session.getToken();
    sleep(RENEW_MS);
    const tokens = await Promise.all([session.getToken(), session.getToken(), session.getToken()]);
    expect(tokens).toEqual(['refreshed', 'refreshed', 'refreshed']);
    expect(refresh).toHaveBeenCalledTimes(1);
    expect(refresh).toHaveBeenCalledWith('first');
  });

  it('refreshes on a timer before the token expires', async () => {
    await session.getToken();
    await vi.advanceTimersByTimeAsync(RENEW_MS - 1);
    expect(refresh).not.toHaveBeenCalled();
    await vi.advanceTimersByTimeAsync(1);
    expect(refresh).toHaveBeenCalledTimes(1);
  });

  it.each([401, 403])('starts a new session when refresh returns %i', async (status) => {
    refresh.mockRejectedValue(failure(status));
    await session.getToken();
    sleep(RENEW_MS);
    expect(await session.getToken()).toBe('second-session');
    expect(onNewSession).toHaveBeenCalledTimes(1);
  });

  it.each([0, 429])('keeps the token and retries after status %i', async (status) => {
    refresh.mockRejectedValueOnce(failure(status));
    await session.getToken();
    sleep(RENEW_MS);
    await expect(session.getToken()).rejects.toThrow(`status ${status}`);
    expect(await session.getToken()).toBe('refreshed');
    expect(refresh).toHaveBeenLastCalledWith('first');
    expect(issue).toHaveBeenCalledTimes(1);
  });

  it('retries a failed timed refresh by itself', async () => {
    refresh.mockRejectedValueOnce(failure(0));
    await session.getToken();
    await vi.advanceTimersByTimeAsync(RENEW_MS + 15000);
    expect(refresh).toHaveBeenCalledTimes(2);
  });

  it('retries a rejected request once with a new token', async () => {
    const request = vi.fn().mockRejectedValueOnce(failure(401)).mockResolvedValue('sent');
    expect(await session.withToken(request)).toBe('sent');
    expect(request.mock.calls).toEqual([['first'], ['refreshed']]);
  });

  it('does not loop on a second 401', async () => {
    const request = vi.fn().mockRejectedValue(failure(401));
    await expect(session.withToken(request)).rejects.toThrow('status 401');
    expect(request).toHaveBeenCalledTimes(2);
  });

  it('does not retry other errors', async () => {
    const request = vi.fn().mockRejectedValue(failure(500));
    await expect(session.withToken(request)).rejects.toThrow('status 500');
    expect(request).toHaveBeenCalledTimes(1);
  });

  it('stops refreshing after stop()', async () => {
    await session.getToken();
    session.stop();
    await vi.advanceTimersByTimeAsync(RENEW_MS * 2);
    expect(refresh).not.toHaveBeenCalled();
  });
});
