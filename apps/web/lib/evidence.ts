/** Finds the words of a passage that an answer repeats, to mark them. */

export type Part = { text: string; cited: boolean };

const plain = (text: string) => text.replace(/\s+/g, " ");

/** The text in the answer that leads up to each [n] marker. */
function claimsFor(answer: string, n: number): string[] {
  const claims: string[] = [];
  let start = 0;
  for (const marker of answer.matchAll(/\[(\d+)\]\.?/g)) {
    if (Number(marker[1]) === n) claims.push(answer.slice(start, marker.index));
    start = marker.index + marker[0].length;
  }
  return claims.map((c) => plain(c).trim()).filter((c) => c.length > 12);
}

export function evidenceIn(passage: string, answer: string, n: number): Part[] {
  const text = plain(passage);
  for (const claim of claimsFor(answer, n)) {
    // Passages are shown shortened, so the end of a long quote may be missing.
    let words = claim;
    while (words.length > 24 && !text.includes(words)) {
      words = words.slice(0, words.lastIndexOf(" ", words.length - 1));
    }
    const at = text.indexOf(words);
    if (at < 0) continue;
    return [
      { text: text.slice(0, at), cited: false },
      { text: words, cited: true },
      { text: text.slice(at + words.length), cited: false },
    ].filter((p) => p.text);
  }
  return [{ text, cited: false }];
}
