"use client";

/** The collection the app pages work on, remembered across visits. */

import { useQuery } from "@tanstack/react-query";
import { createContext, useCallback, useContext, useMemo, useState, type ReactNode } from "react";

import { api } from "@/lib/api";
import type { Collection } from "@/lib/types";

const STORAGE_KEY = "strata:collection";

type CollectionState = {
  collections: Collection[];
  loading: boolean;
  error: Error | null;
  current: Collection | null;
  select: (id: string) => void;
  refresh: () => void;
};

const CollectionContext = createContext<CollectionState | null>(null);

function readStored(): string | null {
  try {
    return typeof window === "undefined" ? null : window.localStorage.getItem(STORAGE_KEY);
  } catch {
    return null;
  }
}

export function CollectionProvider({ children }: { children: ReactNode }) {
  const query = useQuery({ queryKey: ["collections"], queryFn: api.collections });
  const [chosen, setChosen] = useState<string | null>(readStored);

  const select = useCallback((id: string) => {
    setChosen(id);
    try {
      window.localStorage.setItem(STORAGE_KEY, id);
    } catch {
      // storage unavailable (private mode): selection lasts for this visit only
    }
  }, []);

  const value = useMemo<CollectionState>(() => {
    const collections = query.data ?? [];
    // Fall back to the first collection (the public demo sorts first).
    const current = collections.find((c) => c.id === chosen) ?? collections[0] ?? null;
    return {
      collections,
      loading: query.isLoading,
      error: query.error,
      current,
      select,
      refresh: () => void query.refetch(),
    };
  }, [query, chosen, select]);

  return <CollectionContext.Provider value={value}>{children}</CollectionContext.Provider>;
}

export function useCollection(): CollectionState {
  const ctx = useContext(CollectionContext);
  if (!ctx) throw new Error("useCollection must be used inside <CollectionProvider>");
  return ctx;
}
