/** Joins class names, skipping anything that is not a string (`cond && "class"`). */
export function cn(...parts: (string | false | null | undefined)[]): string {
  return parts.filter(Boolean).join(" ");
}
