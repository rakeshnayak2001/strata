"use client";

/** The current collection's layers, and which of them the answer on screen rests on. */

import { useQuery } from "@tanstack/react-query";
import { createContext, useContext, useEffect, useMemo, useState, type ReactNode } from "react";

import { api } from "@/lib/api";
import { useCollection } from "@/lib/collection";
import type { DocumentRow } from "@/lib/types";

export type Mark = { documentId: string; label: string; reading: boolean };

type Layers = {
  documents: DocumentRow[];
  /** Position of a document in the column, which decides its colour and hatch. */
  indexOf: (documentId: string) => number;
  marks: Mark[];
  setMarks: (marks: Mark[]) => void;
};

const LayersContext = createContext<Layers | null>(null);
const NONE: DocumentRow[] = [];

export function LayersProvider({ children }: { children: ReactNode }) {
  const { current } = useCollection();
  const [marks, setMarks] = useState<Mark[]>([]);
  const { data } = useQuery({
    queryKey: ["documents", current?.id],
    queryFn: () => api.documents(current!.id),
    enabled: Boolean(current),
  });
  const value = useMemo<Layers>(() => {
    const documents = data ?? NONE;
    const index = new Map(documents.map((d, i) => [d.id, i]));
    return { documents, indexOf: (id) => index.get(id) ?? 0, marks, setMarks };
  }, [data, marks]);
  return <LayersContext.Provider value={value}>{children}</LayersContext.Provider>;
}

export function useLayers(): Layers {
  const layers = useContext(LayersContext);
  if (!layers) throw new Error("useLayers must be used inside <LayersProvider>");
  return layers;
}

/** Flag these layers in the column while the calling screen is open. */
export function useMarks(marks: Mark[]) {
  const { setMarks } = useLayers();
  const key = JSON.stringify(marks);
  useEffect(() => {
    setMarks(JSON.parse(key) as Mark[]);
    return () => setMarks([]);
  }, [key, setMarks]);
}
