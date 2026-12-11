"use client";

/**
 * Jelly scroll: the list skews and stretches with scroll velocity, then
 * settles back. The transform is written straight to the DOM in a rAF loop
 * (no React state per frame), and is a no-op with reduced motion.
 */

import { useEffect, useRef, type ReactNode } from "react";

import { useReducedMotion } from "@/lib/motion";

export function JellyList({ children, className }: { children: ReactNode; className?: string }) {
  const ref = useRef<HTMLDivElement>(null);
  const reduced = useReducedMotion();

  useEffect(() => {
    const el = ref.current;
    if (!el || reduced) return;
    let last = window.scrollY;
    let velocity = 0;
    let frame = 0;
    const tick = () => {
      const y = window.scrollY;
      const target = Math.max(-40, Math.min(40, y - last));
      last = y;
      velocity += (target - velocity) * 0.18; // ease towards the current speed
      const skew = velocity * 0.12;
      const stretch = 1 + Math.min(Math.abs(velocity) * 0.003, 0.06);
      el.style.transform = `skewY(${skew.toFixed(3)}deg) scaleY(${stretch.toFixed(4)})`;
      frame = requestAnimationFrame(tick);
    };
    frame = requestAnimationFrame(tick);
    return () => {
      cancelAnimationFrame(frame);
      el.style.transform = "";
    };
  }, [reduced]);

  return (
    <div
      ref={ref}
      className={className}
      style={{ transformOrigin: "50% 0%", willChange: "transform" }}
    >
      {children}
    </div>
  );
}
