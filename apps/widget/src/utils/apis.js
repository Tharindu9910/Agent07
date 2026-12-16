const API_BASE = import.meta.env.VITE_API_BASE;

const TIMEOUT_MS = 15000;

export class ApiError extends Error {
  constructor(message, status) {
    super(message);
    this.name = 'ApiError';
    this.status = status;
  }
}

async function request(path, body, token) {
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
  return response;
}

const post = async (path, body, token) => (await request(path, body, token)).json();

// Errors propagate deliberately. Swallowing them here is what left the caller
// reading `.access_token` off undefined, and the typing indicator spinning
// forever on a failed send.
// The server picks the session ID, so a page cannot ask for someone else's.
export const issueWidgetToken = () => post('issue-token', {});

export const refreshWidgetToken = (token) =>
  post('refresh-token', {}, token);

export const sendMessage = (message, token) =>
  post('send-message', { message }, token);

// MP3 of a reply, for reading it aloud. 503 until the backend has a Deepgram key.
export const textToSpeech = async (message, token) =>
  (await request('text-to-speech', { message }, token)).blob();
