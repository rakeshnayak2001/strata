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
  if (error) return <p className="text-soft text-[15px]">The vector space couldn&rsquo;t load.</p>;
  const shared = { selected: null, query: null, onSelect: ignore, spotlight };
  return (
    <div className="bg-tint border-ink/35 relative h-60 shrink-0 overflow-hidden rounded-lg border">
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
        <p className="bg-evidence text-ink pointer-events-none absolute bottom-3 left-3 rounded-sm px-2 py-0.5 text-sm font-semibold">
          {label}
        </p>
      )}
    </div>
  );
}
