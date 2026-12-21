"use client";

import { useSyncExternalStore } from "react";

const QUERY = "(prefers-reduced-motion: reduce)";

function subscribe(callback: () => void) {
  const media = window.matchMedia(QUERY);
  media.addEventListener("change", callback);
  return () => media.removeEventListener("change", callback);
}

/** True when the visitor asked the OS for less motion. Effects fall back to static. */
export function useReducedMotion(): boolean {
  return useSyncExternalStore(
    subscribe,
    () => window.matchMedia(QUERY).matches,
    () => false,
  );
}

let supported: boolean | undefined;
const noSubscription = () => () => {};
function detectWebGL() {
  if (supported === undefined) {
    const gl = document.createElement("canvas").getContext("webgl2");
    supported = !!gl;
    gl?.getExtension("WEBGL_lose_context")?.loseContext();
  }
  return supported;
}
export function useAnimatedScene() {
  const reduced = useReducedMotion();
  const available = useSyncExternalStore(noSubscription, detectWebGL, () => false);
  return !reduced && available;
}
