"use client";

/**
 * When `active` turns true, the card it sits in breaks into particles that
 * stream away to the right: a document becoming chunks and vectors.
 * A small 2D canvas, ~600 particles, runs for about 1.4s then stops.
 */

import { useEffect, useRef } from "react";

import { useReducedMotion } from "@/lib/motion";

export function ParticleDissolve({ active }: { active: boolean }) {
  const canvas = useRef<HTMLCanvasElement>(null);
  const reduced = useReducedMotion();

  useEffect(() => {
    const el = canvas.current;
    if (!active || !el || reduced) return;
    const ctx = el.getContext("2d");
    if (!ctx) return;
    const { width, height } = el.getBoundingClientRect();
    const dpr = Math.min(window.devicePixelRatio || 1, 2);
    el.width = width * dpr;
    el.height = height * dpr;
    ctx.scale(dpr, dpr);

    const particles = Array.from({ length: 600 }, () => {
      const x = Math.random() * width;
      const y = Math.random() * height;
      return {
        x,
        y,
        vx: 1 + Math.random() * 3 + (x / width) * 2,
        vy: (Math.random() - 0.5) * 1.2,
        delay: (x / width) * 0.5 + Math.random() * 0.2, // sweep left to right
        size: 0.6 + Math.random() * 1.4,
        amber: Math.random() < 0.35,
      };
    });
    const start = performance.now();
    let frame = 0;
    const draw = (now: number) => {
      const t = (now - start) / 1000;
      ctx.clearRect(0, 0, width, height);
      let alive = false;
      for (const p of particles) {
        const local = t - p.delay;
        if (local < 0) {
          alive = true;
          continue;
        }
        const life = 1 - local / 0.9;
        if (life <= 0) continue;
        alive = true;
        const px = p.x + p.vx * local * 60;
        const py = p.y + p.vy * local * 60 - local * local * 20;
        ctx.globalAlpha = life;
        ctx.fillStyle = p.amber ? "#e0a85a" : "#ede8df";
        ctx.fillRect(px, py, p.size, p.size);
      }
      if (alive) frame = requestAnimationFrame(draw);
      else ctx.clearRect(0, 0, width, height);
    };
    frame = requestAnimationFrame(draw);
    return () => cancelAnimationFrame(frame);
  }, [active, reduced]);

  return (
    <canvas ref={canvas} aria-hidden className="pointer-events-none absolute inset-0 size-full" />
  );
}
