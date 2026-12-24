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
      className="bg-ground hover:bg-ink rounded-md border border-current px-3 py-1 text-sm font-semibold transition-colors hover:text-white"
    >
      {copied ? "Copied" : label}
    </button>
  );
}
