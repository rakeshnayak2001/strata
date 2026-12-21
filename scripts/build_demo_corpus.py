"""Build the public demo corpus: the Constitution of India as one Markdown
file per Part.

Source: the article-level JSON published by civictech-India
(https://github.com/civictech-India/constitution-of-india), a transcription of
the public Government of India text. The JSON has no Part structure, so this
script adds it: Parts become `#` headings and articles become `##` headings,
which is what the recursive chunker and the citation heading paths rely on.

    git clone --depth 1 https://github.com/civictech-India/constitution-of-india /tmp/coi
    python scripts/build_demo_corpus.py /tmp/coi/constitution_of_india.json data/demo/constitution
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

# (first article of the Part, Part number, Part title), in order. An article
# belongs to the last Part whose first article sorts at or before it.
PARTS: list[tuple[str, str, str]] = [
    ("1", "I", "The Union and its Territory"),
    ("5", "II", "Citizenship"),
    ("12", "III", "Fundamental Rights"),
    ("36", "IV", "Directive Principles of State Policy"),
    ("51A", "IVA", "Fundamental Duties"),
    ("52", "V", "The Union"),
    ("152", "VI", "The States"),
    ("238", "VII", "The States in Part B of the First Schedule"),
    ("239", "VIII", "The Union Territories"),
    ("243", "IX", "The Panchayats"),
    ("243P", "IXA", "The Municipalities"),
    ("243ZH", "IXB", "The Co-operative Societies"),
    ("244", "X", "The Scheduled and Tribal Areas"),
    ("245", "XI", "Relations between the Union and the States"),
    ("264", "XII", "Finance, Property, Contracts and Suits"),
    ("301", "XIII", "Trade, Commerce and Intercourse within the Territory of India"),
    ("308", "XIV", "Services under the Union and the States"),
    ("323A", "XIVA", "Tribunals"),
    ("324", "XV", "Elections"),
    ("330", "XVI", "Special Provisions relating to certain Classes"),
    ("343", "XVII", "Official Language"),
    ("352", "XVIII", "Emergency Provisions"),
    ("361", "XIX", "Miscellaneous"),
    ("368", "XX", "Amendment of the Constitution"),
    ("369", "XXI", "Temporary, Transitional and Special Provisions"),
    ("393", "XXII", "Short Title, Commencement, Authoritative Text in Hindi and Repeals"),
]


def article_id(raw: object) -> str:
    return re.sub(r"\s+", "", str(raw)).upper()


def sort_key(article: str) -> tuple[int, int, str]:
    """243 < 243A < ... < 243Z < 243ZA < 243ZH: number, then suffix length, then suffix."""
    match = re.fullmatch(r"(\d+)([A-Z]*)", article)
    if not match:
        raise ValueError(f"unexpected article id {article!r}")
    number, suffix = match.groups()
    return int(number), len(suffix), suffix


def part_for(article: str) -> tuple[str, str]:
    key = sort_key(article)
    found = PARTS[0]
    for part in PARTS:
        if sort_key(part[0]) <= key:
            found = part
    return found[1], found[2]


def clean(text: str) -> str:
    text = text.replace("\xa0", " ")
    paragraphs = [re.sub(r"[ \t]+", " ", p).strip() for p in re.split(r"\n\s*\n", text)]
    return "\n\n".join(p for p in paragraphs if p)


def main(source: Path, out_dir: Path) -> None:
    articles = json.loads(source.read_text(encoding="utf-8"))
    out_dir.mkdir(parents=True, exist_ok=True)
    for old in out_dir.glob("*.md"):
        old.unlink()

    preamble = next(a for a in articles if article_id(a["article"]) == "0")
    (out_dir / "00-preamble.md").write_text(
        "# Preamble\n\n" + clean(preamble["description"]) + "\n", encoding="utf-8"
    )

    by_part: dict[tuple[str, str], list[dict[str, object]]] = {}
    for article in articles:
        aid = article_id(article["article"])
        if aid == "0":
            continue
        by_part.setdefault(part_for(aid), []).append({**article, "article": aid})

    for index, (number, title) in enumerate(((p[1], p[2]) for p in PARTS), start=1):
        items = sorted(by_part.get((number, title), []), key=lambda a: sort_key(str(a["article"])))
        if not items:
            continue
        lines = [f"# Part {number}: {title}", ""]
        for item in items:
            lines += [f"## Article {item['article']}. {str(item['title']).strip()}", ""]
            lines += [clean(str(item["description"])), ""]
        slug = re.sub(r"[^a-z0-9]+", "-", f"part-{number}-{title}".lower()).strip("-")
        (out_dir / f"{index:02d}-{slug}.md").write_text("\n".join(lines), encoding="utf-8")

    print(f"wrote {len(list(out_dir.glob('*.md')))} files to {out_dir}")


if __name__ == "__main__":
    main(Path(sys.argv[1]), Path(sys.argv[2]))
