"use client";

import { useEffect, useState } from "react";

import { apiFetch, type Health } from "@/lib/api";

type State = { kind: "loading" } | { kind: "up"; version: string } | { kind: "down" };

/** Small pill showing whether the API answers /healthz. */
export function ApiStatus() {
  const [state, setState] = useState<State>({ kind: "loading" });

  useEffect(() => {
    let cancelled = false;
    apiFetch<Health>("/healthz")
      .then((h) => !cancelled && setState({ kind: "up", version: h.version }))
      .catch(() => !cancelled && setState({ kind: "down" }));
    return () => {
      cancelled = true;
    };
  }, []);

  const dot =
    state.kind === "up" ? "bg-emerald-400" : state.kind === "down" ? "bg-red-400" : "bg-muted";
  const label =
    state.kind === "up"
      ? `API online · v${state.version}`
      : state.kind === "down"
        ? "API unreachable"
        : "Checking API…";

  return (
    <span className="border-line text-muted inline-flex w-fit items-center gap-2 rounded-full border px-3 py-1 font-mono text-xs">
      <span className={`size-1.5 rounded-full ${dot}`} />
      {label}
    </span>
  );
}
