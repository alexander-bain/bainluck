/**
 * #14065: maximum wait for live metadata and OG image reads so a slow backend
 * yields the existing `unavailable` no-number fallback instead of stalling the
 * page (standing ruling 5).
 */
export const METADATA_FETCH_TIMEOUT_MS = 2000;

/**
 * Run a live metadata or OG fetch with an `AbortController` time limit across
 * both headers and response body parsing.
 */
export async function withMetadataTimeout<T>(
  run: (signal: AbortSignal) => Promise<T>,
  timeoutMs: number = METADATA_FETCH_TIMEOUT_MS,
): Promise<T> {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeoutMs);
  try {
    return await run(controller.signal);
  } finally {
    clearTimeout(timer);
  }
}
