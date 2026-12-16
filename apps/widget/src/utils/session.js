// Keeps the short-lived widget token usable. The token stays in memory only.

// Renew this long before the server would reject the token.
const MARGIN_MS = 60000;
const MIN_LIFETIME_MS = 5000;
const RETRY_MS = 15000;

export function createSession({ issue, refresh, onNewSession }) {
  let token = null;
  let renewAt = 0;
  let pending = null;
  let timer;
  let stopped = false;

  const schedule = (ms) => {
    clearTimeout(timer);
    if (!stopped) timer = setTimeout(() => renew().catch(() => {}), ms);
  };

  // Timed from `expires_in`, not the token's `exp`, so a wrong computer clock
  // does not matter.
  const accept = ({ data }) => {
    const lifetime = Math.max(data.expires_in * 1000 - MARGIN_MS, MIN_LIFETIME_MS);
    token = data.access_token;
    renewAt = Date.now() + lifetime;
    schedule(lifetime);
  };

  const fetchToken = async () => {
    if (!token) {
      accept(await issue());
      return token;
    }
    try {
      accept(await refresh(token));
    } catch (error) {
      // Anything else (offline, rate limited) may succeed later with this token.
      if (error.status !== 401 && error.status !== 403) throw error;
      accept(await issue());
      onNewSession();
    }
    return token;
  };

  // One request at a time: everyone who asks meanwhile shares its result.
  function renew() {
    pending ??= fetchToken()
      .catch((error) => {
        if (token) schedule(RETRY_MS);
        throw error;
      })
      .finally(() => {
        pending = null;
      });
    return pending;
  }

  // Checks the time as well as relying on the timer, which a sleeping laptop or
  // a background tab can delay by hours.
  const getToken = async () => (token && Date.now() < renewAt ? token : renew());

  const withToken = async (request) => {
    const used = await getToken();
    try {
      return await request(used);
    } catch (error) {
      if (error.status !== 401) throw error;
      return request(token === used ? await renew() : token);
    }
  };

  const stop = () => {
    stopped = true;
    clearTimeout(timer);
  };

  return { getToken, renew, withToken, stop };
}
