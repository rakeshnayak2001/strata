"""Turn PDF, DOCX, Markdown, plain text and HTML into `Block`s.

Structure matters more than it looks: the recursive chunker splits on
headings, and every chunk carries its heading path into the embedding text.
So each parser works to recover headings, not just text:

- PDF:  font sizes. Body text is the most common size; noticeably larger,
        short lines are headings, ranked into levels by size.
- DOCX: paragraph styles ("Heading 1", "Title").
- MD:   `#` headings; fenced code blocks are kept intact.
- HTML: trafilatura extracts the main content as Markdown, which then goes
        through the Markdown parser.
"""

from __future__ import annotations

import io
import re
from collections import Counter
from pathlib import PurePath
from typing import Any

from strata.ingestion.types import Block, ParsedDocument, SourceType, clean_text


class ParseError(ValueError):
    """The input could not be parsed into any text."""


EXTENSIONS: dict[str, SourceType] = {
    ".pdf": "pdf",
    ".docx": "docx",
    ".md": "md",
    ".markdown": "md",
    ".txt": "txt",
    ".text": "txt",
}


def detect_source_type(filename: str) -> SourceType:
    ext = PurePath(filename).suffix.lower()
    if ext not in EXTENSIONS:
        raise ParseError(f"unsupported file type {ext or '(none)'}; use PDF, DOCX, MD or TXT")
    return EXTENSIONS[ext]


def parse_file(data: bytes, filename: str) -> ParsedDocument:
    source_type = detect_source_type(filename)
    fallback_title = PurePath(filename).stem.replace("_", " ").replace("-", " ").strip()
    if source_type == "pdf":
        doc = parse_pdf(data, fallback_title)
    elif source_type == "docx":
        doc = parse_docx(data, fallback_title)
    else:
        text = _decode(data)
        if source_type == "md":
            doc = parse_markdown(text, fallback_title)
        else:
            doc = parse_text(text, fallback_title)
    if not doc.blocks:
        raise ParseError("no extractable text (is this a scanned PDF without OCR?)")
    return doc


def _decode(data: bytes) -> str:
    for encoding in ("utf-8-sig", "cp1252"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    return data.decode("latin-1")


# --- plain text & markdown -----------------------------------------------------


def _paragraphs(text: str) -> list[str]:
    return [p for p in (clean_text(p) for p in re.split(r"\n\s*\n", text)) if p]


def parse_text(text: str, title: str) -> ParsedDocument:
    blocks = [Block(p) for p in _paragraphs(text)]
    return ParsedDocument(title=title, source_type="txt", blocks=blocks)


_MD_HEADING = re.compile(r"^(#{1,6})\s+(.+?)\s*#*\s*$")
_MD_FENCE = re.compile(r"^(```|~~~)")


def parse_markdown(text: str, title: str, source_type: SourceType = "md") -> ParsedDocument:
    blocks: list[Block] = []
    buffer: list[str] = []
    in_fence = False

    def flush() -> None:
        if buffer:
            blocks.extend(Block(p) for p in _paragraphs("\n".join(buffer)))
            buffer.clear()

    for line in text.splitlines():
        if _MD_FENCE.match(line.strip()):
            in_fence = not in_fence
            buffer.append(line)
            continue
        match = None if in_fence else _MD_HEADING.match(line)
        if match:
            flush()
            blocks.append(Block(match.group(2).strip(), kind="heading", level=len(match.group(1))))
        else:
            buffer.append(line)
    flush()

    first_heading = next((b for b in blocks if b.kind == "heading" and b.level == 1), None)
    doc_title = first_heading.text if first_heading else title
    return ParsedDocument(title=doc_title, source_type=source_type, blocks=blocks)


# --- docx ----------------------------------------------------------------------


def parse_docx(data: bytes, title: str) -> ParsedDocument:
    import docx

    try:
        document = docx.Document(io.BytesIO(data))
    except Exception as exc:
        raise ParseError(f"not a valid DOCX file: {exc}") from exc

    blocks: list[Block] = []
    for para in document.paragraphs:
        text = clean_text(para.text)
        if not text:
            continue
        style = (para.style.name if para.style is not None else "") or ""
        if style == "Title":
            blocks.append(Block(text, kind="heading", level=1))
        elif match := re.match(r"Heading (\d)", style):
            blocks.append(Block(text, kind="heading", level=int(match.group(1))))
        else:
            blocks.append(Block(text))

    core_title = document.core_properties.title
    return ParsedDocument(title=core_title or title, source_type="docx", blocks=blocks)


# --- pdf -----------------------------------------------------------------------


def parse_pdf(data: bytes, title: str) -> ParsedDocument:
    import pymupdf

    try:
        pdf = pymupdf.open(stream=data, filetype="pdf")
    except Exception as exc:
        raise ParseError(f"not a valid PDF: {exc}") from exc

    with pdf:
        # Pass 1: collect lines with their dominant font size.
        lines: list[tuple[int, str, float, bool]] = []  # page, text, size, ends_block
        size_chars: Counter[float] = Counter()
        for page_no, page in enumerate(pdf, start=1):
            page_dict: dict[str, Any] = page.get_text("dict")
            for block in page_dict["blocks"]:
                block_lines = block.get("lines", [])
                for i, line in enumerate(block_lines):
                    spans = [s for s in line["spans"] if s["text"].strip()]
                    if not spans:
                        continue
                    text = "".join(s["text"] for s in line["spans"]).strip()
                    size = round(max(s["size"] for s in spans), 1)
                    size_chars[size] += len(text)
                    lines.append((page_no, text, size, i == len(block_lines) - 1))
        meta_title = (pdf.metadata or {}).get("title") or ""

    if not lines:
        return ParsedDocument(title=meta_title or title, source_type="pdf", blocks=[])

    body_size = size_chars.most_common(1)[0][0]
    heading_sizes = sorted({s for _, t, s, _ in lines if s >= body_size * 1.15}, reverse=True)
    level_of = {size: min(i + 1, 6) for i, size in enumerate(heading_sizes)}

    # Pass 2: group lines into paragraphs (PDF blocks) and pick out headings.
    blocks: list[Block] = []
    para: list[str] = []
    para_page = 1

    def flush() -> None:
        nonlocal para
        text = clean_text("\n".join(para))
        if text:
            blocks.append(Block(text.replace("\n", " "), page=para_page))
        para = []

    for page_no, text, size, ends_block in lines:
        if size in level_of and len(text) <= 150:
            flush()
            level = level_of[size]
            prev = blocks[-1] if blocks else None
            if prev and prev.kind == "heading" and prev.level == level and prev.page == page_no:
                # A heading wrapped onto a second line.
                blocks[-1] = Block(f"{prev.text} {text}", kind="heading", level=level, page=page_no)
            else:
                blocks.append(Block(text, kind="heading", level=level, page=page_no))
            continue
        if not para:
            para_page = page_no
        para.append(text)
        if ends_block:
            flush()
    flush()

    # A PDF's first heading is usually a section ("PART I"), not the document's
    # name, so the file name is the better fallback.
    return ParsedDocument(
        title=meta_title or title,
        source_type="pdf",
        blocks=_merge_page_breaks(blocks),
        metadata={"pages": max(b.page or 0 for b in blocks) if blocks else 0},
    )


def _merge_page_breaks(blocks: list[Block]) -> list[Block]:
    """A paragraph that runs onto the next page arrives as two blocks; rejoin
    them when the first one clearly doesn't end a sentence."""
    merged: list[Block] = []
    for block in blocks:
        prev = merged[-1] if merged else None
        if (
            prev is not None
            and prev.kind == block.kind == "paragraph"
            and prev.page != block.page
            and not prev.text.rstrip().endswith((".", ":", ";", "?", "!"))
            and block.text[:1].islower()
        ):
            merged[-1] = Block(f"{prev.text} {block.text}", page=prev.page)
        else:
            merged.append(block)
    return merged


# --- html ----------------------------------------------------------------------


def parse_html(html: str, url: str) -> ParsedDocument:
    import trafilatura

    markdown = trafilatura.extract(
        html,
        url=url,
        output_format="markdown",
        include_tables=True,
        include_links=False,
        include_comments=False,
        favor_precision=True,
    )
    if not markdown:
        raise ParseError("could not find the main content of the page")
    meta = trafilatura.extract_metadata(html, default_url=url)
    title = (meta.title if meta and meta.title else None) or url
    doc = parse_markdown(markdown, title, source_type="url")
    doc.title = title
    if meta and meta.date:
        doc.metadata["published"] = meta.date
    doc.metadata["url"] = url
    return doc
