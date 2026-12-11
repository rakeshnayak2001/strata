/**
 * A static, illustrative rendition of the chat screen, shown under the
 * blueprint lens. It quotes the real Article 20 text, but it is a picture
 * of the UI, not a recorded run, so it shows no timings or costs.
 */

export function AppPreview() {
  return (
    <div className="bg-ink grid size-full grid-cols-[1fr_0.42fr] gap-4 p-[3%] text-[clamp(8px,1.45vw,17px)]">
      <div className="flex flex-col gap-[3%]">
        <p className="text-muted font-mono text-[0.75em] tracking-[0.25em] uppercase">
          Chat · Constitution of India
        </p>
        <p className="font-serif text-[2em] leading-tight">
          Can a person be tried twice for the same crime?
        </p>
        <p className="leading-relaxed">
          No. The Constitution states that “No person shall be prosecuted and punished for the same
          offence more than once”{" "}
          <span className="bg-amber text-ink rounded px-1 font-mono text-[0.8em]">1</span>. It also
          protects an accused person from being “compelled to be a witness against himself”{" "}
          <span className="bg-amber/15 text-amber rounded px-1 font-mono text-[0.8em]">1</span>.
        </p>
        <div className="text-muted flex flex-wrap gap-2 font-mono text-[0.75em]">
          <span className="rounded-full border border-emerald-800/70 bg-emerald-950/40 px-2 text-emerald-300">
            grounded · 100%
          </span>
          <span>hybrid + rerank · 1 source</span>
        </div>
        <div className="border-line mt-auto rounded-full border px-4 py-2 text-[0.9em] text-[#8f877c]">
          Ask Constitution of India…
        </div>
      </div>
      <div className="flex flex-col gap-3">
        <div className="border-line bg-ink-soft rounded-xl border p-3">
          <p className="text-muted mb-2 font-mono text-[0.7em] tracking-[0.2em] uppercase">
            Agent timeline
          </p>
          {[
            ["Route", "lookup"],
            ["Retrieve", "30 candidates"],
            ["Select context", "6 passages"],
            ["Generate", "streamed"],
            ["Critique", "2/2 claims ✓"],
            ["Finalize", "1 citation"],
          ].map(([name, t]) => (
            <div key={name} className="flex items-center justify-between gap-2 py-[2px]">
              <span className="flex items-center gap-2">
                <span className="bg-amber size-[0.5em] rounded-full" />
                {name}
              </span>
              <span className="text-muted font-mono text-[0.8em]">{t}</span>
            </div>
          ))}
        </div>
        <div className="border-amber bg-amber/5 rounded-xl border p-3">
          <p className="font-mono text-[0.75em]">
            <span className="text-amber">1</span> Article 20. Protection in respect of conviction
          </p>
          <p className="text-muted mt-1 text-[0.8em] leading-snug">
            (2) No person shall be prosecuted and punished for the same offence more than once…
          </p>
        </div>
      </div>
    </div>
  );
}
