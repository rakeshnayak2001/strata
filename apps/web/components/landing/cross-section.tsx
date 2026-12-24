import {
  contactPath,
  FAULT,
  floorPath,
  HEIGHT,
  labelAt,
  layerPath,
  PARTS,
  RISE,
  thicknessOf,
  WIDTH,
} from "@/components/landing/ground";
import { layerOf, layerPattern, splitTitle } from "@/lib/layers";

const patterns = [...new Map(PARTS.map((_, i) => [layerPattern(i).id, layerPattern(i).markup]))]
  .map(([, markup]) => markup)
  .join("");

const LABEL_X = 1440;
const faultX = (y: number) => FAULT.x + (FAULT.lean * y) / HEIGHT;

function Block({ side }: { side: "left" | "right" }) {
  const slip = side === "right" ? FAULT.slip : 0;
  return (
    <g clipPath={`url(#${side})`}>
      {PARTS.map(([title], i) => (
        <g key={title}>
          <path d={layerPath(i, slip)} fill={`url(#${layerPattern(i).id})`} />
          <path d={contactPath(i, slip)} fill="none" stroke="#16211f" strokeWidth={1.5} />
        </g>
      ))}
      <path d={floorPath(slip)} fill="#16211f" />
    </g>
  );
}

/** The whole Constitution as ground, folded and faulted. Decoration for the page's one claim. */
export function CrossSection() {
  return (
    <svg
      role="img"
      aria-label={`A cross-section with ${PARTS.length} layers, one for each Part of the Constitution of India`}
      viewBox={`0 ${-RISE} ${WIDTH} ${HEIGHT + RISE}`}
      width={WIDTH}
      height={HEIGHT + RISE}
      style={{ top: -RISE }}
      className="pointer-events-none absolute left-1/2 max-w-none -translate-x-1/2"
    >
      <defs dangerouslySetInnerHTML={{ __html: patterns }} />
      <clipPath id="left">
        <path d={`M0 ${-RISE}H${faultX(-RISE)}L${faultX(HEIGHT)} ${HEIGHT}H0Z`} />
      </clipPath>
      <clipPath id="right">
        <path d={`M${faultX(-RISE)} ${-RISE}H${WIDTH}V${HEIGHT}H${faultX(HEIGHT)}Z`} />
      </clipPath>
      <Block side="left" />
      <Block side="right" />
      <path
        d={`M${faultX(FAULT.slip + 20)} ${FAULT.slip + 20}L${faultX(HEIGHT)} ${HEIGHT}`}
        stroke="#16211f"
        strokeWidth={3}
      />
      <g className="font-sign max-lg:hidden" fontWeight={800}>
        {PARTS.map(([title], i) => {
          // Labels are as big as their layer allows, as on a map.
          const size = Math.min(38, thicknessOf(i) * 0.36);
          if (size < 12) return null;
          const [part, name] = splitTitle(title);
          const { color, dark } = layerOf(i);
          const y = labelAt(i, LABEL_X);
          return (
            <text
              key={title}
              x={LABEL_X}
              fontSize={size}
              fill={dark ? "#ffffff" : "#16211f"}
              stroke={color}
              strokeWidth={size / 2.4}
              strokeLinejoin="round"
              paintOrder="stroke"
            >
              <tspan x={LABEL_X} y={y + (size > 24 ? -size * 0.12 : size * 0.36)}>
                {part}
              </tspan>
              {size > 24 && (
                <tspan x={LABEL_X} y={y + size * 0.72} fontSize={size * 0.62}>
                  {name}
                </tspan>
              )}
            </text>
          );
        })}
      </g>
    </svg>
  );
}
