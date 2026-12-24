"use client";

import Link from "next/link";
import { useState } from "react";

import { cx } from "@/lib/format";
import { useLayers, type Mark } from "@/lib/layers-context";
import { layerStyle } from "@/lib/layers";
import type { DocumentRow } from "@/lib/types";

const passages = (n: number) => `${n} ${n === 1 ? "passage" : "passages"}`;

/** What a layer's flag says: its cited sections, or its title while pointed at. */
function flagText(doc: DocumentRow, marks: Mark[], pointed: boolean) {
  if (pointed) return `${doc.title}, ${passages(doc.chunk_count)}`;
  return [...new Set(marks.map((m) => m.label))].slice(0, 3).join(", ");
}

/**
 * The collection as a column of layers down the edge of every screen. When an
 * answer cites a document its layer keeps its colour and gets a flag, and the
 * rest fade back.
 */
export function Column() {
  const { documents, marks } = useLayers();
  // Marks without a label only keep their layer's colour.
  const [pointed, setPointed] = useState<string | null>(null);
  const indexed = documents.filter((d) => d.chunk_count > 0);
  if (!indexed.length) return <div className="bg-tint h-3 md:h-full" />;

  return (
    <ol
      aria-label="Documents in this collection, by size"
      className="flex h-3 flex-row md:h-full md:flex-col"
    >
      {documents.map((doc, i) => {
        if (!doc.chunk_count) return null;
        const own = marks.filter((m) => m.documentId === doc.id);
        const reading = own.some((m) => m.reading);
        const flagged = pointed === doc.id || own.some((m) => m.label);
        return (
          <li
            key={doc.id}
            className={cx(
              "border-ink/70 relative min-h-[3px] min-w-[2px] basis-0 max-md:border-r md:border-b",
              flagged && "z-10",
            )}
            style={{ flexGrow: doc.chunk_count }}
          >
            <Link
              href={`/app#${doc.id}`}
              aria-label={`${doc.title}, ${passages(doc.chunk_count)}`}
              onMouseEnter={() => setPointed(doc.id)}
              onMouseLeave={() => setPointed(null)}
              onFocus={() => setPointed(doc.id)}
              onBlur={() => setPointed(null)}
              className={cx(
                "absolute inset-0 transition-opacity duration-500 focus-visible:z-10",
                marks.length > 0 && !own.length && "opacity-20 hover:opacity-100",
              )}
              style={layerStyle(i)}
            />
            {flagged && (
              <span
                className={cx(
                  "pointer-events-none absolute top-1/2 left-full hidden -translate-y-1/2 items-center whitespace-nowrap md:flex",
                  pointed === doc.id && "z-20",
                )}
              >
                <span className="bg-ink h-px w-3" />
                <span
                  className={cx(
                    "rounded-sm px-1.5 py-0.5 text-[13px] font-semibold",
                    reading && pointed !== doc.id ? "bg-evidence text-ink" : "bg-ink text-white",
                  )}
                >
                  {flagText(doc, own, pointed === doc.id)}
                </span>
              </span>
            )}
          </li>
        );
      })}
    </ol>
  );
}
