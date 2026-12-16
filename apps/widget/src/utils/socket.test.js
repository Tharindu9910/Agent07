import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { createChatSocket } from './socket';

class FakeSocket {
  static all = [];

  sent = [];
  closed = false;

  constructor(url) {
    this.url = url;
    FakeSocket.all.push(this);
  }

  send(data) {
    this.sent.push(JSON.parse(data));
  }

  close() {
    this.closed = true;
  }
}

const latest = () => FakeSocket.all.at(-1);
const flush = () => vi.advanceTimersByTimeAsync(0);
const refuse = () => latest().onclose({ code: 1008 });

let getToken;
let renew;
let onStatus;
let onMessage;
let chat;

beforeEach(() => {
  vi.useFakeTimers();
  vi.spyOn(Math, 'random').mockReturnValue(1);
  vi.stubGlobal('WebSocket', FakeSocket);
  FakeSocket.all = [];
  getToken = vi.fn().mockResolvedValue('token');
  renew = vi.fn().mockResolvedValue('new-token');
  onStatus = vi.fn();
  onMessage = vi.fn();
  chat = createChatSocket({ url: 'wss://chat/ws', getToken, renew, onStatus, onMessage });
});

afterEach(() => {
  chat.stop();
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

const start = async () => {
  chat.connect();
  await flush();
};

describe('chat socket', () => {
  it('signs in with the first message, not the URL', async () => {
    await start();
    latest().onopen();
    expect(latest().url).toBe('wss://chat/ws');
    expect(latest().sent).toEqual([{ type: 'auth', token: 'token' }]);
    expect(onStatus).toHaveBeenLastCalledWith('online');
  });

  it('backs off between reconnects', async () => {
    await start();
    latest().onclose({ code: 1006 });
    await vi.advanceTimersByTimeAsync(1000);
    latest().onclose({ code: 1006 });
    await vi.advanceTimersByTimeAsync(1999);
    expect(FakeSocket.all).toHaveLength(2);
    await vi.advanceTimersByTimeAsync(1);
    expect(FakeSocket.all).toHaveLength(3);
  });

  it('retries when no token can be fetched', async () => {
    getToken.mockRejectedValueOnce(new Error('offline'));
    await start();
    expect(FakeSocket.all).toHaveLength(0);
    await vi.advanceTimersByTimeAsync(1000);
    expect(FakeSocket.all).toHaveLength(1);
  });

  it('renews and reconnects once after a refusal, then gives up', async () => {
    await start();
    latest().onopen();
    refuse();
    await flush();
    expect(renew).toHaveBeenCalledTimes(1);
    expect(FakeSocket.all).toHaveLength(2);

    latest().onopen();
    refuse();
    await vi.advanceTimersByTimeAsync(60000);
    expect(FakeSocket.all).toHaveLength(2);
    expect(onStatus).toHaveBeenLastCalledWith('unavailable');
  });

  it('forgets a refusal once a connection has lasted', async () => {
    await start();
    refuse();
    await flush();
    latest().onopen();
    await vi.advanceTimersByTimeAsync(10000);
    refuse();
    await flush();
    expect(FakeSocket.all).toHaveLength(3);
  });

  it('opens a single socket when renewing also starts a new session', async () => {
    renew.mockImplementation(async () => {
      chat.connect();
    });
    await start();
    refuse();
    await flush();
    expect(FakeSocket.all).toHaveLength(2);
  });

  it('ignores a socket it has replaced', async () => {
    await start();
    const old = latest();
    await start();
    old.onmessage({ data: 'stale' });
    old.onclose({ code: 1006 });
    await vi.advanceTimersByTimeAsync(60000);
    expect(old.closed).toBe(true);
    expect(onMessage).not.toHaveBeenCalled();
    expect(FakeSocket.all).toHaveLength(2);
  });

  it('makes senders wait until it is open', async () => {
    await start();
    const done = vi.fn();
    chat.whenOpen().then(done);
    await flush();
    expect(done).not.toHaveBeenCalled();
    latest().onopen();
    await flush();
    expect(done).toHaveBeenCalled();
  });

  it('fails a send when it cannot open in time', async () => {
    await start();
    const result = expect(chat.whenOpen()).rejects.toThrow('Not connected');
    await vi.advanceTimersByTimeAsync(5000);
    await result;
  });

  it('tries again when a user sends after it gave up', async () => {
    await start();
    refuse();
    await flush();
    refuse();
    await flush();
    const waiting = chat.whenOpen();
    await flush();
    expect(FakeSocket.all).toHaveLength(3);
    latest().onopen();
    await waiting;
  });

  it('stays closed after stop()', async () => {
    await start();
    chat.stop();
    latest().onclose({ code: 1006 });
    await vi.advanceTimersByTimeAsync(60000);
    expect(FakeSocket.all).toHaveLength(1);
  });
});
