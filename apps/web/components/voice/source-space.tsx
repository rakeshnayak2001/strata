"use client";

import { useQuery } from "@tanstack/react-query";
import dynamic from "next/dynamic";

import { StaticSpace } from "@/components/explore/static-space";
import { Spinner } from "@/components/ui/primitives";
import { api } from "@/lib/api";
import { useAnimatedScene } from "@/lib/motion";

const loading = () => (
  <div className="flex size-full items-center justify-center">
    <Spinner />
  </div>
);
const VectorSpace = dynamic(() => import("@/components/explore/vector-space"), {
  ssr: false,
  loading,
});

const NOTHING_HIDDEN = new Set<number>();
const ignore = () => {};

/** The collection's vector space, with the source being read aloud lit up. */
export function SourceSpace({
  collectionId,
  spotlight,
  label,
}: {
  collectionId: string;
  spotlight: string[];
  label: string | null;
}) {
  const animated = useAnimatedScene();
  const { data, error } = useQuery({
    queryKey: ["projection", collectionId],
    queryFn: () => api.projection(collectionId),
    staleTime: 60_000,
  });
  if (error) return <p className="text-muted p-5 text-xs">The vector space couldn&rsquo;t load.</p>;
  const shared = { selected: null, query: null, onSelect: ignore, spotlight };
  return (
    <div className="relative h-56 overflow-hidden rounded-2xl">
      {!data ? (
        loading()
      ) : animated ? (
        <VectorSpace
          {...shared}
          projection={data}
          hiddenDocs={NOTHING_HIDDEN}
          reducedMotion={false}
        />
      ) : (
        <StaticSpace {...shared} projection={data} />
      )}
      {label && (
        <p className="bg-ink/80 border-amber/40 text-amber pointer-events-none absolute bottom-3 left-3 rounded-full border px-3 py-1 text-xs">
          {label}
        </p>
      )}
    </div>
  );
}
