"use client";

import { useState } from "react";

export function CopyButtonClient({ text, label }: { text: string; label: string }) {
  const [copied, setCopied] = useState(false);
  return (
    <button
      type="button"
      onClick={async () => {
        try {
          await navigator.clipboard.writeText(text);
          setCopied(true);
          setTimeout(() => setCopied(false), 1500);
        } catch {
          // clipboard blocked: leave the text selectable
        }
      }}
      className="border-line text-muted hover:text-paper rounded-full border px-3 py-1 font-mono text-[11px]"
    >
      {copied ? "Copied" : label}
    </button>
  );
}
