// The chat socket: signs in with the current token and reconnects when dropped.
import { backoff } from './backoff';

// The server closes with this when it refuses the token or the session ends.
const POLICY_VIOLATION = 1008;

// The socket opens before the server has checked the token, so "open" alone
// does not mean accepted. It has to outlast the server's sign-in timeout.
const STABLE_MS = 10000;

const OPEN_WAIT_MS = 5000;

export function createChatSocket({ url, getToken, renew, onMessage, onStatus }) {
  let socket = null;
  let generation = 0; // handlers of a replaced socket compare against this
  let attempt = 0;
  let refusals = 0;
  let open = false;
  let gaveUp = false;
  let stopped = false;
  let reconnectTimer;
  let stableTimer;
  const waiters = new Set();

  const drop = () => {
    generation += 1;
    open = false;
    clearTimeout(reconnectTimer);
    clearTimeout(stableTimer);
    socket?.close();
    socket = null;
  };

  const retry = () => {
    reconnectTimer = setTimeout(connect, backoff(attempt));
    attempt += 1;
  };

  const accepted = () => {
    attempt = 0;
    refusals = 0;
  };

  async function connect() {
    drop();
    if (stopped) return;
    gaveUp = false;
    const mine = generation;

    let token;
    try {
      token = await getToken();
    } catch {
      if (mine === generation) {
        onStatus('offline');
        retry();
      }
      return;
    }
    if (mine !== generation) return;

    socket = new WebSocket(url);

    socket.onopen = () => {
      if (mine !== generation) return;
      socket.send(JSON.stringify({ type: 'auth', token }));
      open = true;
      onStatus('online');
      stableTimer = setTimeout(accepted, STABLE_MS);
      waiters.forEach((resolve) => resolve());
      waiters.clear();
    };

    socket.onmessage = (event) => {
      if (mine !== generation) return;
      accepted();
      onMessage(event.data);
    };

    socket.onclose = async (event) => {
      if (mine !== generation) return;
      open = false;
      clearTimeout(stableTimer);
      onStatus('offline');

      if (event.code !== POLICY_VIOLATION) {
        retry();
        return;
      }

      // One more try with a new token. A second refusal in a row would only loop.
      refusals += 1;
      if (refusals > 1) {
        gaveUp = true;
        onStatus('unavailable');
        return;
      }
      try {
        await renew();
      } catch {
        // connect() asks for a token again and backs off if that fails.
      }
      if (mine === generation) connect();
    };

    socket.onerror = () => socket?.close();
  }

  // Replies arrive on this socket, so a message must not be sent without it.
  const whenOpen = () => {
    if (open) return Promise.resolve();
    if (gaveUp) {
      refusals = 0;
      connect();
    }
    return new Promise((resolve, reject) => {
      const done = () => {
        clearTimeout(timeout);
        resolve();
      };
      const timeout = setTimeout(() => {
        waiters.delete(done);
        reject(new Error('Not connected. Please try again.'));
      }, OPEN_WAIT_MS);
      waiters.add(done);
    });
  };

  const stop = () => {
    stopped = true;
    drop();
  };

  return { connect, whenOpen, stop };
}
