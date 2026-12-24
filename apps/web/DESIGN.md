# Strata's look

A collection of documents drawn as a stratigraphic column, the chart geologists use for layers of rock. Chosen with [Impeccable](https://impeccable.style) on 24 December 2026. It replaces a near-black look with an amber accent and italic serif headings.

## The one idea

Each document is a layer. Its thickness is its number of passages. Its colour and hatch follow it everywhere: the column at the edge of every screen, the citation numbers, the source list, the 3D view and the document list. A reader can match an answer to its source by eye.

- `lib/layers.ts` holds the 14 colours and 8 hatches. Colours are close to the international geological chart, and hatches follow the usual symbols for rock types. Neighbouring layers never share either.
- `components/app/column.tsx` is the column. When an answer cites a document, its layer keeps its colour and gets a flag, and the others fade.
- `components/landing/ground.ts` draws the landing page from the real passage counts, folded and faulted.

## Colour

White ground, one ink (`#16211f`), and the layers. Outside the layers, yellow (`#ffe83d`) means one thing: these are the words the answer rests on, or the words being read aloud. Green and red are for verdicts and always come with an icon or words.

## Type

- **Atkinson Hyperlegible Next** for text. Legal references mix 1, l and I, as in "clause (1)(l)", and this face keeps them apart. Its mono is for code and identifiers only.
- **National Park** for headings, drawn from the routed signs on park trails.

## Rules

- Work areas differ by ground, not by boxes inside boxes.
- No label above a heading, no tracked capitals, no italics for emphasis.
- Controls are the standard ones. The world supplies colour, type and the column, never the navigation.
- One motion: the drill comes down, the passage opens, the words are marked. Reduced motion shows the end state.
- Copy says what happens in plain words: "Not in these documents", not "abstained".
