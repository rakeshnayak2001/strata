/**
 * The geometry of the landing page's cross-section. Every layer is a Part of the
 * Constitution, as thick as its number of passages in the demo collection.
 */

/** [title, passages], from the demo collection. */
export const PARTS: [string, number][] = [
  ["Preamble", 1],
  ["Part I: The Union and its Territory", 4],
  ["Part II: Citizenship", 7],
  ["Part III: Fundamental Rights", 35],
  ["Part IV: Directive Principles of State Policy", 19],
  ["Part IVA: Fundamental Duties", 1],
  ["Part V: The Union", 110],
  ["Part VI: The States", 94],
  ["Part VII: The States in Part B of the First Schedule", 1],
  ["Part VIII: The Union Territories", 11],
  ["Part IX: The Panchayats", 19],
  ["Part IXA: The Municipalities", 19],
  ["Part IXB: The Co-operative Societies", 15],
  ["Part X: The Scheduled and Tribal Areas", 3],
  ["Part XI: Relations between the Union and the States", 21],
  ["Part XII: Finance, Property, Contracts and Suits", 39],
  ["Part XIII: Trade, Commerce and Intercourse", 6],
  ["Part XIV: Services under the Union and the States", 19],
  ["Part XIVA: Tribunals", 5],
  ["Part XV: Elections", 7],
  ["Part XVI: Special Provisions relating to certain Classes", 20],
  ["Part XVII: Official Language", 13],
  ["Part XVIII: Emergency Provisions", 16],
  ["Part XIX: Miscellaneous", 14],
  ["Part XX: Amendment of the Constitution", 2],
  ["Part XXI: Temporary, Transitional and Special Provisions", 36],
  ["Part XXII: Short Title, Commencement and Repeals", 4],
];
export const PASSAGES = PARTS.reduce((sum, [, n]) => sum + n, 0);

/** The drawing is this wide and centred, so wide screens see more of it. */
export const WIDTH = 2800;
const PX_PER_PASSAGE = 2.1;
const THINNEST = 7;
/** Room above the first layer for the folds. */
const CREST = 56;
/** Right of the fault the ground has been pushed up, beside the headline. */
export const FAULT = { x: 1735, lean: 240, slip: -292 };
/** How far the drawing reaches above the point where depth starts. */
export const RISE = 380;

const thickness = PARTS.map(([, n]) => Math.max(THINNEST, n * PX_PER_PASSAGE));
const tops = thickness.map((_, i) => CREST + thickness.slice(0, i).reduce((a, b) => a + b, 0));
export const DEPTH = tops.at(-1)! + thickness.at(-1)!;
export const HEIGHT = Math.ceil(DEPTH + 120);

/** How far the folding has moved the rock at x. Deeper layers are folded less. */
function fold(x: number, depth: number): number {
  const strength = 1 - 0.45 * (depth / DEPTH);
  return strength * (26 * Math.sin(x / 270 + 0.6) + 11 * Math.sin(x / 118 + 2));
}

const at = (x: number, depth: number, slip = 0) => depth + fold(x, depth) + slip;

function edge(depth: number, slip: number, reverse = false): string {
  const points: string[] = [];
  for (let x = 0; x <= WIDTH; x += 40) points.push(`${x} ${at(x, depth, slip).toFixed(1)}`);
  if (reverse) points.reverse();
  return points.join("L");
}

/** The outline of layer i, on one side of the fault. */
export function layerPath(i: number, slip: number): string {
  // Each layer reaches under the next one, so no gap shows between them.
  const bottom = i === PARTS.length - 1 ? DEPTH : tops[i] + thickness[i] + 6;
  return `M${edge(tops[i], slip)}L${edge(bottom, slip, true)}Z`;
}
export const contactPath = (i: number, slip: number) => `M${edge(tops[i], slip)}`;
export const floorPath = (slip: number) => `M${edge(DEPTH, slip)}L${WIDTH} ${HEIGHT}L0 ${HEIGHT}Z`;

/** Where a passage lies: `share` is how far through its Part it comes, 0 to 1. */
export function depthOf(part: number, share: number, x: number): number {
  return at(x, tops[part] + thickness[part] * share);
}
export const labelAt = (i: number, x: number, slip = 0) => at(x, tops[i] + thickness[i] / 2, slip);
export const thicknessOf = (i: number) => thickness[i];
