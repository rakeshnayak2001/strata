"use client";

import { useRouter } from "next/navigation";
import { useRef, useState, type CSSProperties } from "react";

import { CrossSection } from "@/components/landing/cross-section";
import { depthOf, HEIGHT, PASSAGES, WIDTH } from "@/components/landing/ground";
import { Icon } from "@/components/ui/icons";
import { Button } from "@/components/ui/primitives";
import { cx } from "@/lib/format";

/** Answers the live demo gave on 24 December 2026, word for word. */
const RECORDED = [
  {
    question: "Can a person be tried twice for the same crime?",
    answer: "No person shall be prosecuted and punished for the same offence more than once.",
    source: "Article 20, clause (2)",
    part: 3,
    share: 11 / 35,
  },
  {
    question: "Who appoints the Governor of a State?",
    answer:
      "The Governor of a State shall be appointed by the President by warrant under his hand and seal.",
    source: "Article 155",
    part: 7,
    share: 3 / 94,
  },
  {
    question: "What is the official language of the Union?",
    answer: "The official language of the Union shall be Hindi in Devanagari script.",
    source: "Article 343, clause (1)",
    part: 21,
    share: 0.2,
  },
  { question: "What is the GST rate on gold jewellery?" },
] as const;

/** Distance of the drill from the middle of the page, on wide and narrow screens. */
const DRILL = { wide: -540, narrow: -165 };

export function Hero() {
  const router = useRouter();
  const [shown, setShown] = useState(0);
  const [question, setQuestion] = useState<string>(RECORDED[0].question);
  const result = useRef<HTMLDivElement>(null);
  const example = RECORDED[shown];
  const found = "answer" in example ? example : null;
  const depth = (offset: number) =>
    found ? depthOf(found.part, found.share, WIDTH / 2 + offset) : 24;
  const wide = depth(DRILL.wide);
  const style = {
    "--wide": `${wide}px`,
    "--narrow": `${depth(DRILL.narrow)}px`,
    "--drill-time": found ? `${Math.round(450 + wide * 0.9)}ms` : "0ms",
  } as CSSProperties;

  const show = (i: number) => {
    setShown(i);
    setQuestion(RECORDED[i].question);
    // Deep answers lie below the fold: go down with the drill.
    requestAnimationFrame(() =>
      result.current?.scrollIntoView({ behavior: "smooth", block: "nearest" }),
    );
  };

  return (
    <div className="overflow-x-clip">
      <div className="relative z-10 mx-auto max-w-[1240px] px-5 pt-8 md:px-8 md:pt-12">
        <h1 className="max-w-[17ch] text-[clamp(2.6rem,6.6vw,5.2rem)] leading-[0.98] tracking-[-0.035em]">
          Every answer shows the line it came from
        </h1>
        <p className="mt-5 max-w-[50ch] text-lg md:text-xl">
          Strata answers questions about your documents, typed or spoken, and checks each sentence
          against the passage it cites. This is the Constitution of India: ask it anything.
        </p>
        <form
          className="border-ink bg-ground focus-within:outline-ink mt-7 flex max-w-[720px] items-center gap-1.5 rounded-lg border-2 p-1.5 focus-within:outline-2"
          onSubmit={(e) => {
            e.preventDefault();
            if (question.trim()) router.push(`/app/chat?q=${encodeURIComponent(question.trim())}`);
          }}
        >
          <input
            value={question}
            onChange={(e) => setQuestion(e.target.value)}
            aria-label="Ask the Constitution of India"
            placeholder="Ask the Constitution of India"
            className="placeholder:text-soft min-w-0 flex-1 bg-transparent px-3 py-2 text-lg outline-none"
          />
          <Button type="submit" variant="primary" className="min-h-12 px-6 text-base">
            <span>
              Ask<span className="max-sm:hidden"> it live</span>
            </span>
          </Button>
        </form>
        <div
          role="group"
          aria-label="Questions already answered"
          className="flex h-40 flex-col justify-center gap-1 pl-10 lg:h-16 lg:flex-row lg:items-center lg:justify-start lg:gap-6 lg:pl-20"
        >
          {RECORDED.map((r, i) => (
            <button
              key={r.question}
              type="button"
              aria-pressed={shown === i}
              onClick={() => show(i)}
              className={cx(
                "w-fit py-1 text-left text-[15px] underline-offset-4",
                shown === i ? "font-semibold" : "text-soft hover:text-ink underline",
              )}
            >
              {
                ["Tried twice?", "Who appoints a Governor?", "Official language?", "GST on gold?"][
                  i
                ]
              }
            </button>
          ))}
        </div>
      </div>

      <section
        aria-label="Where the answer is"
        className="relative"
        style={{ height: HEIGHT, ...style }}
      >
        <CrossSection />
        <div key={shown} className="absolute inset-0">
          {found && (
            <span
              aria-hidden
              className="drill bg-ink absolute -top-40 left-[calc(50%-165px)] h-[calc(var(--narrow)+10rem)] w-[5px] lg:-top-16 lg:left-[calc(50%-540px)] lg:h-[calc(var(--wide)+4rem)]"
            />
          )}
          <div
            ref={result}
            aria-live="polite"
            className="surface border-ink bg-ground absolute top-[calc(var(--narrow)-1.4rem)] left-[calc(50%-165px)] w-[min(520px,calc(50vw+150px))] scroll-my-24 rounded-lg border-2 p-4 md:p-5 lg:top-[calc(var(--wide)-1.4rem)] lg:left-[calc(50%-540px)]"
          >
            {found ? (
              <>
                <p className="font-sign text-xl font-extrabold">{found.source}</p>
                <p className="mt-1.5 text-lg leading-relaxed">
                  <mark className="evidence">{found.answer}</mark>
                </p>
                <p className="text-pass mt-2 flex items-center gap-1.5 text-[15px] font-semibold">
                  <Icon name="check" /> Supported by the passage it cites
                </p>
              </>
            ) : (
              <>
                <p className="font-sign text-xl font-extrabold">Not in these documents</p>
                <p className="mt-1.5 text-lg leading-relaxed">
                  Strata searched {PASSAGES} passages. None supports an answer, so it doesn&rsquo;t
                  give one.
                </p>
              </>
            )}
          </div>
        </div>
      </section>
    </div>
  );
}
