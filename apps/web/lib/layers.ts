/**
 * A collection drawn as a stratigraphic column: one layer per document, as thick
 * as its number of passages, in the colours of the international geological chart
 * with the hatching geologists use for rock types. A document keeps its colour
 * and hatch on every screen, so a citation can be matched to its layer by eye.
 */

import type { CSSProperties } from "react";

type Hatch = { size: [number, number]; draw: string };

const HATCHES = {
  sandstone: {
    size: [14, 14],
    draw: '<circle cx="3" cy="3" r="1.1"/><circle cx="10" cy="10" r="1.1"/>',
  },
  shale: { size: [20, 12], draw: '<path d="M1 3h9M11 9h8" fill="none"/>' },
  limestone: { size: [26, 16], draw: '<path d="M0 .5h26M0 8.5h26M6.5 0v8M19.5 8v8" fill="none"/>' },
  dolomite: { size: [14, 14], draw: '<path d="M-2 16 16-2M-2 2 2-2M12 16l4-4" fill="none"/>' },
  granite: { size: [18, 18], draw: '<path d="M2 5h6M5 2v6M11 14h6M14 11v6" fill="none"/>' },
  volcanic: { size: [20, 16], draw: '<path d="m2 2 3 5 3-5M12 10l3 5 3-5" fill="none"/>' },
  conglomerate: {
    size: [24, 18],
    draw: '<circle cx="6" cy="5" r="3" fill="none"/><circle cx="17" cy="13" r="3.5" fill="none"/>',
  },
  gneiss: { size: [24, 9], draw: '<path d="M0 4c4-4 8-4 12 0s8 4 12 0" fill="none"/>' },
} satisfies Record<string, Hatch>;

export type HatchName = keyof typeof HATCHES;

/** `dark` layers carry white lines and white text. */
export type Layer = { color: string; hatch: HatchName; dark: boolean };

const LAYERS: Layer[] = [
  { color: "#f7ef6d", hatch: "sandstone", dark: false },
  { color: "#ffc02e", hatch: "limestone", dark: false },
  { color: "#fd8f4a", hatch: "shale", dark: false },
  { color: "#7fc64e", hatch: "granite", dark: false },
  { color: "#34b2c9", hatch: "limestone", dark: false },
  { color: "#8a2f9b", hatch: "volcanic", dark: true },
  { color: "#ffd84a", hatch: "sandstone", dark: false },
  { color: "#f0553b", hatch: "gneiss", dark: false },
  { color: "#b9e4bb", hatch: "conglomerate", dark: false },
  { color: "#00866a", hatch: "shale", dark: true },
  { color: "#e6b3dc", hatch: "dolomite", dark: false },
  { color: "#3f7fd0", hatch: "granite", dark: true },
  { color: "#d99a3f", hatch: "volcanic", dark: false },
  { color: "#9adbe0", hatch: "gneiss", dark: false },
];

export function layerOf(index: number): Layer {
  return LAYERS[Math.max(0, index) % LAYERS.length];
}

const line = (layer: Layer) => (layer.dark ? "rgba(255,255,255,.55)" : "rgba(22,33,31,.42)");

/** The layer as a CSS background. */
export function layerStyle(index: number): CSSProperties {
  const layer = layerOf(index);
  const { size, draw } = HATCHES[layer.hatch];
  const ink = line(layer);
  const svg = `<svg xmlns="http://www.w3.org/2000/svg" width="${size[0]}" height="${size[1]}" stroke="${ink}" stroke-width="1" fill="${ink}">${draw}</svg>`;
  return {
    backgroundColor: layer.color,
    backgroundImage: `url("data:image/svg+xml,${encodeURIComponent(svg)}")`,
  };
}

/** The layer as an SVG pattern, for shapes that aren't boxes. */
export function layerPattern(index: number): { id: string; markup: string } {
  const layer = layerOf(index);
  const { size, draw } = HATCHES[layer.hatch];
  const ink = line(layer);
  const id = `layer-${index % LAYERS.length}`;
  return {
    id,
    markup: `<pattern id="${id}" width="${size[0]}" height="${size[1]}" patternUnits="userSpaceOnUse"><rect width="${size[0]}" height="${size[1]}" fill="${layer.color}"/><g stroke="${ink}" stroke-width="1" fill="${ink}">${draw}</g></pattern>`,
  };
}

/** "Part III: Fundamental Rights" -> ["Part III", "Fundamental Rights"] */
export function splitTitle(title: string): [string, string] {
  const at = title.indexOf(": ");
  return at > 0 && at < 14 ? [title.slice(0, at), title.slice(at + 2)] : [title, ""];
}

/** "Article 20. Protection in respect of…" -> "Article 20" */
export function shortSource(heading: string): string {
  return (
    heading.match(/^(article|section|chapter|clause|rule|part|schedule)\s+[\w.]*\w/i)?.[0] ??
    heading
  );
}
