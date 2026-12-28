#!/usr/bin/env python3
"""Ingest PDF and Markdown documents into chunked JSON with source metadata.

Safety guarantee:
  - Every ingested chunk is written with `"verified": false` and
    `"review_status": "UNVERIFIED: ..."`.
  - Default output path is `backend/knowledge/ingested_chunks.json` so the
    curated `backend/knowledge/chunks.json` is NEVER overwritten accidentally.

Metadata preserved per chunk:
  - PDF (.pdf): `source`, `source_type: "pdf"`, `page` (1-indexed), `locator`, `chunk_index`
  - Markdown (.md / .markdown): `source`, `source_type: "markdown"`, `heading` (breadcrumb), `locator`, `chunk_index`

Usage:
  python scripts/ingest_docs.py --input docs/model_card.md
  python scripts/ingest_docs.py --input path/to/guideline.pdf --tags menstrual,androgen
  python scripts/ingest_docs.py --input docs/ --output backend/knowledge/ingested_chunks.json --chunk-size 180 --chunk-overlap 40
"""
import argparse
import json
import os
import re
from typing import Any, Dict, List, Optional, Tuple

DEFAULT_OUTPUT = os.path.join(
    os.path.dirname(__file__), "..", "backend", "knowledge", "ingested_chunks.json"
)
_HEADING_RE = re.compile(r"^(#{1,6})\s+(.*)$")


def _clean_text(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "").strip())


def chunk_words(text: str, chunk_size: int = 180, chunk_overlap: int = 40) -> List[str]:
    """Split text into overlapping word-window chunks."""
    if chunk_size <= 0:
        raise ValueError("chunk_size must be positive")
    if chunk_overlap < 0 or chunk_overlap >= chunk_size:
        raise ValueError("chunk_overlap must satisfy 0 <= chunk_overlap < chunk_size")
    words = _clean_text(text).split()
    if not words:
        return []
    if len(words) <= chunk_size:
        return [" ".join(words)]
    step = chunk_size - chunk_overlap
    chunks = []
    start = 0
    while start < len(words):
        end = start + chunk_size
        chunks.append(" ".join(words[start:end]))
        if end >= len(words):
            break
        start += step
    return chunks


def _slugify(name: str) -> str:
    stem = os.path.splitext(os.path.basename(name))[0]
    slug = re.sub(r"[^A-Za-z0-9]+", "-", stem).strip("-").upper()
    return slug or "DOC"


def ingest_pdf(
    pdf_path: str,
    chunk_size: int = 180,
    chunk_overlap: int = 40,
    tags: Optional[List[str]] = None,
) -> List[Dict[str, Any]]:
    """Extract text page-by-page from a PDF using PyMuPDF and chunk with page metadata."""
    import pymupdf

    source = os.path.basename(pdf_path)
    slug = _slugify(source)
    out: List[Dict[str, Any]] = []
    doc = pymupdf.open(pdf_path)
    try:
        for page_num in range(len(doc)):
            page_text = doc[page_num].get_text("text")
            for idx, piece in enumerate(chunk_words(page_text, chunk_size, chunk_overlap), start=1):
                cid = f"PDF-{slug}-P{page_num + 1:03d}-C{idx:02d}"
                out.append({
                    "id": cid,
                    "tags": list(tags or ["general"]),
                    "source": source,
                    "source_type": "pdf",
                    "page": page_num + 1,
                    "chunk_index": idx,
                    "url": "",
                    "locator": f"Page {page_num + 1}",
                    "verified": False,
                    "text": piece,
                    "review_status": "UNVERIFIED: ingested from PDF; requires clinician review",
                })
    finally:
        doc.close()
    return out


def parse_markdown_sections(md_text: str) -> List[Tuple[str, str]]:
    """Split Markdown into (heading_breadcrumb, body_text) sections."""
    heading_stack: List[Tuple[int, str]] = []
    sections: List[Tuple[str, str]] = []
    buf: List[str] = []

    def _current_heading() -> str:
        return " > ".join(h for _, h in heading_stack) or "Document Root"

    def _flush():
        body = "\n".join(buf).strip()
        if body:
            sections.append((_current_heading(), body))
        buf.clear()

    in_code_fence = False
    for line in md_text.splitlines():
        if line.strip().startswith("```"):
            in_code_fence = not in_code_fence
            buf.append(line)
            continue
        if not in_code_fence:
            m = _HEADING_RE.match(line.strip())
            if m:
                _flush()
                level = len(m.group(1))
                title = m.group(2).strip()
                while heading_stack and heading_stack[-1][0] >= level:
                    heading_stack.pop()
                heading_stack.append((level, title))
                continue
        buf.append(line)
    _flush()
    return sections


def _strip_markdown_noise(text: str) -> str:
    text = re.sub(r"```.*?```", " ", text, flags=re.S)
    text = re.sub(r"!\[[^\]]*\]\([^)]+\)", " ", text)
    text = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", text)
    text = re.sub(r"[*_`>#|]+", " ", text)
    return _clean_text(text)


def ingest_markdown(
    md_path: str,
    chunk_size: int = 180,
    chunk_overlap: int = 40,
    tags: Optional[List[str]] = None,
) -> List[Dict[str, Any]]:
    """Split a Markdown file by headings and chunk each section with heading metadata."""
    source = os.path.basename(md_path)
    slug = _slugify(source)
    with open(md_path, "r", encoding="utf-8") as f:
        md_text = f.read()

    out: List[Dict[str, Any]] = []
    sec_counter = 0
    for heading, body in parse_markdown_sections(md_text):
        cleaned = _strip_markdown_noise(body)
        if not cleaned:
            continue
        sec_counter += 1
        for idx, piece in enumerate(chunk_words(cleaned, chunk_size, chunk_overlap), start=1):
            cid = f"MD-{slug}-S{sec_counter:02d}-C{idx:02d}"
            out.append({
                "id": cid,
                "tags": list(tags or ["general"]),
                "source": source,
                "source_type": "markdown",
                "heading": heading,
                "chunk_index": idx,
                "url": "",
                "locator": heading,
                "verified": False,
                "text": piece,
                "review_status": "UNVERIFIED: ingested from Markdown; requires clinician review",
            })
    return out


def ingest_path(
    input_path: str,
    chunk_size: int = 180,
    chunk_overlap: int = 40,
    tags: Optional[List[str]] = None,
) -> List[Dict[str, Any]]:
    """Ingest a single .pdf/.md file or recursively scan a directory."""
    files: List[str] = []
    if os.path.isdir(input_path):
        for root, _, names in os.walk(input_path):
            for name in sorted(names):
                if name.lower().endswith((".pdf", ".md", ".markdown")):
                    files.append(os.path.join(root, name))
    elif os.path.isfile(input_path):
        files.append(input_path)
    else:
        raise FileNotFoundError(f"Input path not found: {input_path}")

    chunks: List[Dict[str, Any]] = []
    for path in files:
        lower = path.lower()
        if lower.endswith(".pdf"):
            chunks.extend(ingest_pdf(path, chunk_size, chunk_overlap, tags=tags))
        elif lower.endswith((".md", ".markdown")):
            chunks.extend(ingest_markdown(path, chunk_size, chunk_overlap, tags=tags))
    return chunks


def main() -> int:
    parser = argparse.ArgumentParser(description="Ingest PDF/Markdown docs into MahilaSakhi chunk JSON.")
    parser.add_argument("--input", required=True, help="Path to a PDF/Markdown file or directory")
    parser.add_argument("--output", default=DEFAULT_OUTPUT, help="Output JSON path")
    parser.add_argument("--chunk-size", type=int, default=180, help="Words per chunk (default: 180)")
    parser.add_argument("--chunk-overlap", type=int, default=40, help="Overlapping words (default: 40)")
    parser.add_argument("--tags", default="general", help="Comma-separated domain tags (default: general)")
    args = parser.parse_args()

    tags = [t.strip() for t in args.tags.split(",") if t.strip()]
    chunks = ingest_path(args.input, args.chunk_size, args.chunk_overlap, tags=tags)
    os.makedirs(os.path.dirname(os.path.abspath(args.output)), exist_ok=True)
    with open(args.output, "w", encoding="utf-8") as f:
        json.dump(chunks, f, indent=2, ensure_ascii=False)

    print(f"Ingested {len(chunks)} UNVERIFIED chunks from {args.input} -> {args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
