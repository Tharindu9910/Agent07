const API_BASE = import.meta.env.VITE_API_BASE;

const TIMEOUT_MS = 15000;

export class ApiError extends Error {
  constructor(message, status) {
    super(message);
    this.name = 'ApiError';
    this.status = status;
  }
}

export function generateUUID() {
  const id = crypto.randomUUID();
  try {
    sessionStorage.setItem('ssId', id);
  } catch {
    // Storage throws outright in Safari private mode.
  }
  return id;
}

async function post(path, body, token) {
  let response;
  try {
    response = await fetch(`${API_BASE}/${path}`, {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        ...(token ? { Authorization: `Bearer ${token}` } : {}),
      },
      body: JSON.stringify(body),
      // axios was not setting a timeout either, so a hung request previously
      // left the UI waiting forever.
      signal: AbortSignal.timeout(TIMEOUT_MS),
    });
  } catch (cause) {
    throw new ApiError(
      cause.name === 'TimeoutError' ? 'Request timed out' : 'Network error',
      0
    );
  }

  if (!response.ok) {
    throw new ApiError(`Request failed (${response.status})`, response.status);
  }
  return response.json();
}

// Errors propagate deliberately. Swallowing them here is what left the caller
// reading `.access_token` off undefined, and the typing indicator spinning
// forever on a failed send.
export const issueWidgetToken = (sessionId) =>
  post('issue-token', { session_id: sessionId });

export const sendMessage = (message, token) =>
  post('send-message', { message }, token);
