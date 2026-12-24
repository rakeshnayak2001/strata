# Product

<!-- impeccable:product-schema 1 -->

_Written from the repository and the owner's requests on 24 December 2026. Lines marked (inferred) have not been confirmed._

## Platform

web

## Users

- People who need an answer from a long document and must be able to check it: a law student or a clerk with the Constitution open. (inferred)
- Recruiters and AI engineers who open the live demo for a few minutes to judge how it was built. They look for proof, not claims.

## Product Purpose

Ask a question about a set of documents, by typing or by voice, and get an answer whose every sentence points at the passage it came from. It succeeds when a reader can confirm an answer, or see that there isn't one, without leaving the page.

## Positioning

Each sentence is checked against its cited passage before it counts as an answer, and before it is spoken. When the documents don't contain the answer, Strata says so.

## Operating Context

The public demo holds the Constitution of India: 27 documents, 541 passages. It is read-only and needs no sign-in. The same collections are available to AI agents through MCP.

## Capabilities and Constraints

- Six working screens: Workspace, Chat, Explore, Evals, Traces, Connect. Plus a landing page.
- The demo runs without a language model, so its answers are quoted sentences. The interface must say so.
- Voice: hold or tap to talk, interrupt by speaking. The source being read is lit in the 3D view.
- The app is also exported as static files, so nothing may need a server to render.

## Brand Commitments

- Name: Strata.
- The owner rejected the earlier look (near-black, amber accent, italic serif, small tracked labels) as generic AI design. It replaces the palette and type named in PROJECT_BRIEF.md.
- 3D must show something true about the product. (from the brief)

## Evidence on Hand

- Retrieval benchmark: `evals/reports/benchmark.json`. Voice measurements: `evals/reports/voice.json`.
- No customers, testimonials or press. Don't invent any.

## Product Principles

1. Show the evidence next to the claim.
2. Say when there is no answer.
3. Real numbers only.
4. Working screens stay familiar. Character comes from type, colour, density and one move of their own.

## Accessibility & Inclusion

WCAG AA contrast, keyboard operation and reduced motion. Typing always works where voice does.
