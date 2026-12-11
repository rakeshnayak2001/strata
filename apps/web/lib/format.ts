/** Small display helpers shared by the app pages. */

export function ms(value: number | null | undefined): string {
  if (value == null) return "–";
  if (value < 1) return `${value.toFixed(2)} ms`;
  if (value < 1000) return `${Math.round(value)} ms`;
  return `${(value / 1000).toFixed(value < 10_000 ? 2 : 1)} s`;
}

export function pct(value: number | null | undefined, digits = 0): string {
  return value == null ? "–" : `${(value * 100).toFixed(digits)}%`;
}

export function usd(value: number | null | undefined): string {
  if (value == null) return "–";
  if (value === 0) return "$0";
  if (value < 0.01) return `$${value.toFixed(5)}`;
  return `$${value.toFixed(3)}`;
}

export function num(value: number | null | undefined, digits = 3): string {
  return value == null ? "–" : value.toFixed(digits);
}

export function ago(iso: string): string {
  const seconds = (Date.now() - new Date(iso).getTime()) / 1000;
  if (seconds < 60) return "just now";
  if (seconds < 3600) return `${Math.floor(seconds / 60)}m ago`;
  if (seconds < 86400) return `${Math.floor(seconds / 3600)}h ago`;
  return new Date(iso).toLocaleDateString(undefined, { day: "numeric", month: "short" });
}

/** A fixed, colour-blind-friendly-ish categorical palette for documents. */
export const DOC_COLORS = [
  "#e0a85a",
  "#6fb3b8",
  "#c9776b",
  "#9aa86b",
  "#b48ccf",
  "#d8c27a",
  "#6f8fc9",
  "#d08fb0",
  "#7fbf95",
  "#c99a6b",
  "#8fa3b8",
  "#e3896b",
  "#a3c4d9",
  "#bfae8f",
  "#9ec27a",
  "#cf8a8a",
];

export function docColor(index: number): string {
  return DOC_COLORS[index % DOC_COLORS.length];
}

export function cx(...parts: (string | false | null | undefined)[]): string {
  return parts.filter(Boolean).join(" ");
}
