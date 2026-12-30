// Fetches a lesson's background answers one after another, so the server is not asked for them all at once.
// Shared by the lessons whose answers are keyed by one number (river, water).

// Calls `load` for each value in order, skipping the known ones. Stops at once when `stopped()` says the page or
// the effect is gone, and at the first failure, which it returns (null when every value loaded or it was stopped).
export async function warmInOrder(
  values: readonly number[], stopped: () => boolean, isKnown: (value: number) => boolean, load: (value: number) => Promise<unknown>,
): Promise<{ error: unknown } | null> {
  for (const value of values) {
    if (stopped()) return null;
    if (isKnown(value)) continue;
    try {
      await load(value);
    } catch (error) {
      return stopped() ? null : { error };
    }
  }
  return null;
}
