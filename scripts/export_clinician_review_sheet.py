#!/usr/bin/env python3
"""Export all clinical chunks in `backend/knowledge/chunks.json` into Markdown and CSV
clinician review sheets. NEVER modifies `chunks.json` or flips `verified` to true.

Usage:
  python scripts/export_clinician_review_sheet.py
"""
import csv
import json
import os
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
CHUNKS_PATH = os.path.join(ROOT, "backend", "knowledge", "chunks.json")
OUT_MD = os.path.join(ROOT, "docs", "clinician_review_sheet.md")
OUT_CSV = os.path.join(ROOT, "docs", "clinician_review_sheet.csv")


def export_sheets(chunks_path: str = CHUNKS_PATH, out_md: str = OUT_MD, out_csv: str = OUT_CSV) -> int:
    with open(chunks_path, "r", encoding="utf-8") as f:
        chunks = json.load(f)

    verified_n = sum(1 for c in chunks if c.get("verified") is True)
    unverified_n = len(chunks) - verified_n

    # 1. Markdown review sheet
    lines = [
        "# MahilaSakhi Clinical Guideline Chunk Review Sheet",
        "",
        "> **Status:** **0 / {total}** chunks verified by a clinician (`verified: false` in `backend/knowledge/chunks.json`).".replace("{total}", str(len(chunks))) if verified_n == 0 else
        f"> **Status:** **{verified_n} / {len(chunks)}** chunks verified by a clinician.",
        "> **Rule:** Only a qualified clinician may approve flipping `verified: true` via `python scripts/verify_chunks.py --set-verified <ID>` after checking the exact wording and locator against the primary source.",
        "",
        "## Summary",
        f"- **Source file:** `backend/knowledge/chunks.json`",
        f"- **Total chunks:** {len(chunks)} (Verified: {verified_n} | Unverified: {unverified_n})",
        "",
        "| # | Chunk ID | Domain Tags | Locator | Verified |",
        "|---:|---|---|---|---|",
    ]
    for idx, c in enumerate(chunks, 1):
        lines.append(
            f"| {idx} | `{c['id']}` | {', '.join(c.get('tags', []))} | {c.get('locator', '')} | `{str(bool(c.get('verified', False))).lower()}` |"
        )

    lines.extend(["", "---", "", "## Detailed Chunk Review Cards", ""])
    for idx, c in enumerate(chunks, 1):
        lines.extend([
            f"### {idx}. `{c['id']}`",
            f"- **Verified in repo:** `{str(bool(c.get('verified', False))).lower()}`",
            f"- **Review status:** {c.get('review_status', 'UNVERIFIED')}",
            f"- **Domain tags:** {', '.join(c.get('tags', []))}",
            f"- **Primary source:** {c.get('source', '')}",
            f"- **Locator:** {c.get('locator', '')}",
            f"- **Source URL:** {c.get('url', 'N/A')}",
            "",
            "**Chunk text (to check verbatim / accuracy against source):**",
            f"> {c.get('text', '')}",
            "",
            "**Clinician sign-off:**",
            "- [ ] Approved as written (`verified: true`)",
            "- [ ] Needs wording/locator edit before approval",
            "- [ ] Reject / remove",
            "- **Reviewer name & credential:** ____________________________",
            "- **Review date:** _______________",
            "- **Notes / required edits:** ________________________________",
            "",
            "---",
            "",
        ])

    os.makedirs(os.path.dirname(out_md), exist_ok=True)
    with open(out_md, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))

    # 2. CSV review sheet (Excel / Google Sheets ready)
    fieldnames = [
        "index", "id", "verified", "tags", "source", "locator", "url",
        "text", "review_status", "clinician_decision", "reviewer_name_credential",
        "review_date", "clinician_notes",
    ]
    with open(out_csv, "w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        for idx, c in enumerate(chunks, 1):
            writer.writerow({
                "index": idx,
                "id": c["id"],
                "verified": bool(c.get("verified", False)),
                "tags": ";".join(c.get("tags", [])),
                "source": c.get("source", ""),
                "locator": c.get("locator", ""),
                "url": c.get("url", ""),
                "text": c.get("text", ""),
                "review_status": c.get("review_status", ""),
                "clinician_decision": "",
                "reviewer_name_credential": "",
                "review_date": "",
                "clinician_notes": "",
            })

    print(f"Exported {len(chunks)} chunks (verified={verified_n}, unverified={unverified_n}) -> {out_md} & {out_csv}")
    return len(chunks)


if __name__ == "__main__":
    export_sheets()
