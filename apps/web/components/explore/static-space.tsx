"use client";

import { layerOf } from "@/lib/layers";
import type { ProjectedQuery, Projection } from "@/lib/types";

/** The first two axes as SVG, for reduced motion and browsers without WebGL. */
export function StaticSpace({
  projection,
  query,
  hiddenDocs,
  selected,
  onSelect,
  spotlight = [],
}: {
  projection: Projection;
  query: ProjectedQuery | null;
  hiddenDocs?: Set<number>;
  selected: string | null;
  onSelect: (chunkId: string) => void;
  spotlight?: string[];
}) {
  return (
    <svg
      role="group"
      aria-label="Static PCA projection"
      viewBox="-1.35 -1.35 2.7 2.7"
      className="size-full"
    >
      {projection.points
        .filter((p) => !hiddenDocs?.has(p.doc))
        .map((p) => {
          const hit = query?.hits.some((h) => h.chunk_id === p.chunk_id);
          const lit = spotlight.includes(p.chunk_id);
          return (
            <g key={p.chunk_id} data-lit={lit || undefined}>
              {hit && query?.point && (
                <line
                  x1={query.point.x}
                  y1={-query.point.y}
                  x2={p.x}
                  y2={-p.y}
                  stroke="#16211f"
                  strokeWidth={0.004}
                />
              )}
              {lit && <circle cx={p.x} cy={-p.y} r={0.11} fill="#ffe83d" opacity={0.7} />}
              <circle
                cx={p.x}
                cy={-p.y}
                r={lit ? 0.045 : hit || selected === p.chunk_id ? 0.032 : 0.017}
                stroke="#16211f"
                strokeWidth={0.004}
                fill={lit || selected === p.chunk_id ? "#ffe83d" : layerOf(p.doc).color}
                role="button"
                aria-label={p.heading ?? "Chunk " + p.ordinal}
                tabIndex={0}
                onClick={() => onSelect(p.chunk_id)}
                onKeyDown={(e) => {
                  if (e.key === "Enter" || e.key === " ") onSelect(p.chunk_id);
                }}
              >
                <title>{p.heading}</title>
              </circle>
            </g>
          );
        })}
      {query?.point && <circle cx={query.point.x} cy={-query.point.y} r={0.035} fill="#16211f" />}
    </svg>
  );
}
