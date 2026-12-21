"use client";

/**
 * Letter portal: a giant word filled with layered "strata" (background-clip:
 * text). Scrolling zooms into the stem of its first letter until the fill
 * covers the screen, then the workspace invitation fades in on top.
 *
 * The zoom origin is the centre of the "I", measured from the DOM, so it
 * stays correct at any font size or viewport width.
 */

import gsap from "gsap";
import { ScrollTrigger } from "gsap/ScrollTrigger";
import { useEffect, useRef, type ReactNode } from "react";

import { cx } from "@/lib/format";
import { useReducedMotion } from "@/lib/motion";

const STRATA_FILL =
  "repeating-linear-gradient(176deg, #e0a85a 0 7%, #b97f34 7% 11%, #ede8df 11% 15%, #8f6a3d 15% 22%, #2a2622 22% 25%, #d8b27a 25% 33%)";

export function LetterPortal({ children }: { children: ReactNode }) {
  const section = useRef<HTMLElement>(null);
  const word = useRef<HTMLHeadingElement>(null);
  const portalLetter = useRef<HTMLSpanElement>(null);
  const inside = useRef<HTMLDivElement>(null);
  const reduced = useReducedMotion();

  useEffect(() => {
    if (reduced || !section.current || !word.current || !portalLetter.current || !inside.current)
      return;
    gsap.registerPlugin(ScrollTrigger);
    const wordEl = word.current;
    const letter = portalLetter.current;
    const insideEl = inside.current;

    const setOrigin = () => {
      wordEl.style.transform = "none";
      const w = wordEl.getBoundingClientRect();
      const l = letter.getBoundingClientRect();
      wordEl.style.transformOrigin = `${l.left - w.left + l.width / 2}px ${l.top - w.top + l.height * 0.55}px`;
    };
    setOrigin();

    const trigger = ScrollTrigger.create({
      trigger: section.current,
      start: "top top",
      end: "bottom bottom",
      scrub: 0.5,
      onRefreshInit: setOrigin,
      onUpdate: (self) => {
        const p = self.progress;
        const zoom = Math.pow(140, gsap.utils.clamp(0, 1, p / 0.85));
        wordEl.style.transform = `scale(${zoom})`;
        insideEl.style.opacity = String(gsap.utils.clamp(0, 1, (p - 0.78) / 0.15));
        insideEl.style.pointerEvents = p > 0.85 ? "auto" : "none";
      },
    });
    return () => trigger.kill();
  }, [reduced]);

  if (reduced) {
    return (
      <section className="relative overflow-hidden py-28" style={{ background: STRATA_FILL }}>
        <div className="bg-ink/70 absolute inset-0" />
        <div className="relative">{children}</div>
      </section>
    );
  }

  return (
    <section ref={section} className="relative h-[260vh]">
      <div className="sticky top-0 flex h-dvh items-center justify-center overflow-hidden">
        <h2
          ref={word}
          aria-label="Inside"
          className={cx(
            "bg-clip-text text-center font-sans text-[26vw] leading-none font-black tracking-tighter text-transparent will-change-transform select-none",
          )}
          style={{ backgroundImage: STRATA_FILL, backgroundSize: "100% 100%" }}
        >
          <span ref={portalLetter}>I</span>NSIDE
        </h2>
        <div
          ref={inside}
          className="absolute inset-0 opacity-0"
          style={{ background: STRATA_FILL }}
        >
          <div className="bg-ink/70 absolute inset-0" />
          <div className="relative flex h-full items-center justify-center">{children}</div>
        </div>
      </div>
    </section>
  );
}
