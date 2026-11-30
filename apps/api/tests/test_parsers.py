from __future__ import annotations

import io

import pytest

from strata.ingestion.parsers import (
    ParseError,
    detect_source_type,
    parse_file,
    parse_html,
    parse_markdown,
)
from strata.ingestion.types import Block, ParsedDocument, clean_text


def test_markdown_headings_and_paragraphs() -> None:
    doc = parse_markdown(
        "# Monetary Policy\n\nIntro text.\n\n## Repo rate\n\nThe repo rate is 6.5%.\n"
        "Second line of the same paragraph.\n\n```\n# not a heading\n```\n",
        "fallback",
    )
    assert doc.title == "Monetary Policy"
    kinds = [(b.kind, b.level, b.text[:12]) for b in doc.blocks]
    assert kinds[:4] == [
        ("heading", 1, "Monetary Pol"),
        ("paragraph", 0, "Intro text."),
        ("heading", 2, "Repo rate"),
        ("paragraph", 0, "The repo rat"),
    ]
    # A '#' inside a fenced code block is code, not a heading.
    assert not any(b.kind == "heading" and "not a heading" in b.text for b in doc.blocks)


def test_text_file_split_into_paragraphs() -> None:
    doc = parse_file(b"First para\nstill first.\n\n\nSecond para.", "notes.txt")
    assert [b.text for b in doc.blocks] == ["First para\nstill first.", "Second para."]
    assert doc.title == "notes"


def test_docx_heading_styles() -> None:
    import docx

    document = docx.Document()
    document.add_heading("Fundamental Rights", level=1)
    document.add_paragraph("Equality before law.")
    document.add_heading("Article 14", level=2)
    document.add_paragraph("The State shall not deny to any person equality before the law.")
    buf = io.BytesIO()
    document.save(buf)

    doc = parse_file(buf.getvalue(), "rights.docx")
    assert [(b.kind, b.level) for b in doc.blocks] == [
        ("heading", 1),
        ("paragraph", 0),
        ("heading", 2),
        ("paragraph", 0),
    ]


def _make_pdf() -> bytes:
    import pymupdf

    pdf = pymupdf.open()
    page = pdf.new_page()
    page.insert_text((72, 72), "PART III", fontsize=20)
    page.insert_text((72, 110), "Article 21 protects life and personal liberty.", fontsize=11)
    page.insert_text((72, 126), "No person shall be deprived of his life.", fontsize=11)
    page = pdf.new_page()
    page.insert_text((72, 72), "PART IV", fontsize=20)
    page.insert_text((72, 110), "Directive principles of state policy.", fontsize=11)
    data: bytes = pdf.tobytes()
    return data


def test_pdf_headings_from_font_size_and_pages() -> None:
    doc = parse_file(_make_pdf(), "constitution.pdf")
    headings = [(b.text, b.page) for b in doc.blocks if b.kind == "heading"]
    assert headings == [("PART III", 1), ("PART IV", 2)]
    paragraphs = [b for b in doc.blocks if b.kind == "paragraph"]
    assert paragraphs[0].page == 1
    assert "personal liberty" in paragraphs[0].text
    assert doc.metadata["pages"] == 2


def test_empty_pdf_is_a_parse_error() -> None:
    import pymupdf

    pdf = pymupdf.open()
    pdf.new_page()
    with pytest.raises(ParseError, match="no extractable text"):
        parse_file(pdf.tobytes(), "scan.pdf")


def test_corrupt_files_are_parse_errors() -> None:
    with pytest.raises(ParseError):
        parse_file(b"not a pdf", "x.pdf")
    with pytest.raises(ParseError):
        parse_file(b"not a docx", "x.docx")


def test_unsupported_extension() -> None:
    with pytest.raises(ParseError, match="unsupported file type"):
        detect_source_type("slides.pptx")


def test_html_main_content_extraction() -> None:
    html = """<html><head><title>RBI Circular on KYC</title></head><body>
      <nav>Home | About | Contact</nav>
      <article><h1>Master Direction on KYC</h1>
      <p>Regulated entities shall undertake customer due diligence before opening an account.
      This applies to all banks and non-banking financial companies operating in India.</p>
      <h2>Periodic updation</h2>
      <p>KYC records shall be updated at least once every two years for high risk customers,
      and once every ten years for low risk customers, as specified by the Reserve Bank.</p>
      </article><footer>Copyright 2024</footer></body></html>"""
    doc = parse_html(html, "https://rbi.org.in/kyc")
    assert doc.source_type == "url"
    assert "customer due diligence" in doc.text
    assert "Home | About" not in doc.text
    assert any(b.kind == "heading" and "Periodic updation" in b.text for b in doc.blocks)


def test_content_hash_ignores_whitespace_and_case() -> None:
    a = ParsedDocument("t", "txt", [Block("Hello   World")])
    b = ParsedDocument("t", "txt", [Block("hello world")])
    c = ParsedDocument("t", "txt", [Block("hello there")])
    assert a.content_hash == b.content_hash != c.content_hash


def test_clean_text_rejoins_hyphenation() -> None:
    assert clean_text("consti-\ntution  of­ India") == "constitution of India"
