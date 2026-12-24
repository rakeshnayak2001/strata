import type { Metadata } from "next";
import {
  Atkinson_Hyperlegible_Mono,
  Atkinson_Hyperlegible_Next,
  National_Park,
} from "next/font/google";

import { Providers } from "@/components/providers";

import "./globals.css";

// Text is set in Atkinson Hyperlegible because legal references mix 1, l and I.
// Headings are in National Park, drawn from the routed signs on park trails.
const text = Atkinson_Hyperlegible_Next({ variable: "--font-atkinson", subsets: ["latin"] });
const mono = Atkinson_Hyperlegible_Mono({ variable: "--font-atkinson-mono", subsets: ["latin"] });
const sign = National_Park({ variable: "--font-national-park", subsets: ["latin"] });

export const metadata: Metadata = {
  title: "Strata: answers that show the line they came from",
  description:
    "Ask your documents by typing or by voice. Every sentence of the answer is checked against the passage it cites.",
};

export default function RootLayout({ children }: LayoutProps<"/">) {
  return (
    <html lang="en" className={`${text.variable} ${mono.variable} ${sign.variable} antialiased`}>
      <body className="min-h-dvh font-sans">
        <Providers>{children}</Providers>
      </body>
    </html>
  );
}
