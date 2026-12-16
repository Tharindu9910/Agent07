const BASE_MS = 1000;
const MAX_MS = 30000;

// Doubles per attempt up to a ceiling. The random half spreads out the widgets
// that all lost the server at the same moment, so they do not return together.
export function backoff(attempt, random = Math.random) {
  const ceiling = Math.min(MAX_MS, BASE_MS * 2 ** attempt);
  return ceiling / 2 + random() * (ceiling / 2);
}
