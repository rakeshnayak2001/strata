import type { Metadata } from "next";
import { Inter, Instrument_Serif, JetBrains_Mono } from "next/font/google";
import { Providers } from "@/components/providers";

import "./globals.css";

// Visual language: a serif display face with italic accents, a clean sans
// for UI text, and a mono for chunk ids, scores and code.
const sans = Inter({ variable: "--font-inter", subsets: ["latin"] });
const serif = Instrument_Serif({
  variable: "--font-instrument-serif",
  subsets: ["latin"],
  weight: "400",
  style: ["normal", "italic"],
});
const mono = JetBrains_Mono({
  variable: "--font-jetbrains-mono",
  subsets: ["latin"],
});

export const metadata: Metadata = {
  title: "Strata: your docs, as a tool any AI agent can use",
  description:
    "An agentic RAG engine with hybrid retrieval, a groundedness critic, evals and an MCP server.",
};

export default function RootLayout({ children }: LayoutProps<"/">) {
  return (
    <html lang="en" className={`${sans.variable} ${serif.variable} ${mono.variable} antialiased`}>
      <body className="bg-ink text-paper min-h-dvh font-sans">
        <Providers>{children}</Providers>
      </body>
    </html>
  );
}
