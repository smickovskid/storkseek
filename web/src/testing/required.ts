// Test fixtures must exist: fail at the lookup rather than silently skipping an interaction.
export function required<T>(value: T | null | undefined): T {
  if (value == null) throw new Error("Missing test fixture value");
  return value;
}
