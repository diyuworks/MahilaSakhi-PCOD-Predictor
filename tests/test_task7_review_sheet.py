import csv
import json
import os

ROOT = os.path.join(os.path.dirname(__file__), "..")


def test_clinician_review_sheet_exports_all_chunks_unverified():
    with open(os.path.join(ROOT, "backend", "knowledge", "chunks.json"), encoding="utf-8") as f:
        chunks = json.load(f)

    assert len(chunks) == 11
    assert all(c["verified"] is False for c in chunks)

    md_path = os.path.join(ROOT, "docs", "clinician_review_sheet.md")
    csv_path = os.path.join(ROOT, "docs", "clinician_review_sheet.csv")
    assert os.path.exists(md_path)
    assert os.path.exists(csv_path)

    md_text = open(md_path, encoding="utf-8").read()
    with open(csv_path, encoding="utf-8") as f:
        rows = list(csv.DictReader(f))

    assert len(rows) == len(chunks)
    for c in chunks:
        assert c["id"] in md_text
        assert c["source"] in md_text
    assert all(r["verified"].lower() == "false" for r in rows)
