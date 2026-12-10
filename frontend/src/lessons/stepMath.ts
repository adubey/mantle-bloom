// Step and number helpers shared by the lesson components (#1225).

export function nextIndex(index: number, count: number): number {
  return Math.min(index + 1, count - 1);
}

export function previousIndex(index: number): number {
  return Math.max(index - 1, 0);
}

export function formatSigned(value: number): string {
  return value > 0 ? `+${value}` : String(value);
}
