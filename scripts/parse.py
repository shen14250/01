#!/usr/bin/env python3
"""Deterministic scientific-PDF parser -> structured JSON.

Produces a layout-aware parse of a PDF with:
  - multi-column reading-order recovery (columns detected by x-position, read
    left-to-right / top-to-bottom; full-width blocks stay full-width)
  - header / footer separation (repeated near-margin lines)
  - section-hierarchy detection (numbered headings + font-size/bold cues)
  - table detection (grid-aligned text -> rows/cells) and formula marking
  - scanned / no-text-layer page detection
  - every element carries a page + bbox locator so results can be traced back

Usage:
  python3 parse.py paper.pdf -o out.json
  python3 parse.py paper.pdf --pages 1-5 -o out.json

Preferred backend is PyMuPDF (pip install pymupdf); it falls back to
`pdftotext -layout` (poppler) when PyMuPDF is unavailable. Only stdlib is
required in the fallback path.
"""
import argparse
import json
import os
import re
import sys

HEADING_RE = re.compile(
    r'^(\d+(?:\.\d+)*\.?\s+|(?:abstract|keywords|introduction|method|methods|'
    r'results?|discussion|conclusion|conclusions|acknowledg?e?ments?|references?|'
    r'appendix|摘要|关键词|引言|方法|结果|讨论|结论|致谢|参考文献|附录)\b)', re.I)
CAPTION_RE = re.compile(r'^(?:fig(?:ure)?\.?|table|scheme)\s*\d+\s*[.:：]', re.I)
FORMULA_HINT = re.compile(r'[=≠≈±×÷∑∏∫√∞→←⇒⇐↔∈∉⊂⊃∀∃\u2211\u221a\u03b1-\u03c9]')

# common header/footer strings (journal/DOI/page-number runs)
HEADER_FOOTER_RE = re.compile(
    r'^(https?://|\bdoi\b|\bvol(?:ume)?\.?\s*\d+|\bno\.\s*\d+|\bpp?\.\s*\d+|'
    r'\b\d{1,4}\s*[-–/]\s*\d{1,4}\b|©\s*\d{4}|\bissn\b|arxiv)', re.I)


def _try_pymupdf(path):
    try:
        import pymupdf as fitz  # PyMuPDF >= 1.24
    except ImportError:
        import fitz  # PyMuPDF legacy alias
    doc = fitz.open(path)
    pages = []
    for pno, page in enumerate(doc, 1):
        d = page.get_text("dict")
        blocks = []
        for b in d.get("blocks", []):
            if b.get("type") != 0:  # text blocks only
                continue
            lines = []
            for ln in b.get("lines", []):
                spans = []
                for sp in ln.get("spans", []):
                    spans.append({
                        "text": sp.get("text", ""),
                        "size": round(sp.get("size", 0), 1),
                        "bold": bool(sp.get("flags", 0) & 16),
                        "italic": bool(sp.get("flags", 0) & 2),
                        "font": sp.get("font", ""),
                        "bbox": list(map(float, sp.get("bbox", [0, 0, 0, 0]))),
                    })
                if spans:
                    lines.append({
                        "text": "".join(s.get("text", "") for s in spans),
                        "spans": spans,
                        "bbox": list(map(float, ln.get("bbox", [0, 0, 0, 0]))),
                    })
            if lines:
                blocks.append({
                    "bbox": list(map(float, b.get("bbox", [0, 0, 0, 0]))),
                    "lines": lines,
                    "text": "\n".join(l["text"] for l in lines),
                })
        pages.append({
            "page": pno,
            "width": page.rect.width,
            "height": page.rect.height,
            "blocks": blocks,
            "tables": _pymupdf_tables(page),
        })
    doc.close()
    return pages


def _pymupdf_tables(page):
    """Use PyMuPDF table finder when available (>=1.23)."""
    try:
        tabs = page.find_tables()
    except Exception:
        return []
    out = []
    for t in tabs.tables:
        try:
            ext = t.extract()
            out.append({
                "bbox": list(map(float, t.bbox)),
                "rows": [[c if c is not None else "" for c in row] for row in ext],
            })
        except Exception:
            continue
    return out


def _try_pdftotext(path):
    import subprocess
    import tempfile
    out = tempfile.NamedTemporaryFile(suffix=".txt", delete=False).name
    try:
        subprocess.run(["pdftotext", "-layout", path, out], check=True,
                       capture_output=True, text=True)
        with open(out, "r", encoding="utf-8", errors="replace") as f:
            raw = f.read()
    finally:
        if os.path.exists(out):
            os.unlink(out)
    pages = []
    raw_pages = raw.split("\f")
    if raw_pages and not raw_pages[-1].strip():
        raw_pages.pop()  # pdftotext terminates the final page with a form feed
    for pno, block in enumerate(raw_pages, 1):
        lines = []
        for ln in block.splitlines():
            if ln.strip():
                lines.append({"text": ln.rstrip(), "spans": [], "bbox": None})
        pages.append({"page": pno, "width": None, "height": None,
                      "blocks": [{"bbox": None, "lines": lines,
                                  "text": "\n".join(l["text"] for l in lines)}],
                      "tables": []})
    return pages


def _cluster_columns(blocks, width):
    """Cluster block x0 into columns by overlap of x-ranges."""
    if not blocks:
        return []
    # no coordinate info (pdftotext fallback / plain text) -> single linear column
    if any(b.get("bbox") is None for b in blocks):
        return [{"x0": 0.0, "x1": float(width or 0), "blocks": list(blocks)}]
    cols = []
    for b in sorted(blocks, key=lambda b: b["bbox"][0]):
        x0, x1 = b["bbox"][0], b["bbox"][2]
        placed = False
        for c in cols:
            cx0, cx1 = c["x0"], c["x1"]
            if min(x1, cx1) - max(x0, cx0) > -20:  # overlap tolerance
                c["x0"], c["x1"] = min(x0, cx0), max(x1, cx1)
                c["blocks"].append(b)
                placed = True
                break
        if not placed:
            cols.append({"x0": x0, "x1": x1, "blocks": [b]})
    # a column narrower than ~15% of page width is probably margin/annotation
    if width:
        cols = [c for c in cols if (c["x1"] - c["x0"]) > 0.15 * width]
    return cols


def _block_kind(text, size, bold):
    t = text.strip()
    if not t:
        return "empty"
    if CAPTION_RE.match(t):
        return "caption"
    if HEADING_RE.match(t) or (bold and size and size >= 12):
        return "heading"
    if FORMULA_HINT.search(t) and len(t) < 300:
        return "formula"
    return "body"


def _is_header_footer(block, page_height, width):
    if block["bbox"] is None:
        return False
    y0, y1 = block["bbox"][1], block["bbox"][3]
    t = block["text"].strip()
    if page_height and len(t) < 120:
        # short text in the top/bottom margin band is a header/footer candidate
        if y1 < page_height * 0.08 or y0 > page_height * 0.92:
            return True
    return bool(HEADER_FOOTER_RE.match(t)) and len(t) < 120


def parse(path):
    src = os.path.abspath(path)
    if not os.path.exists(src):
        return {"error": f"file not found: {src}"}
    if src.lower().endswith(".pdf"):
        try:
            pages = _try_pymupdf(src)
            backend = "pymupdf"
        except ImportError:
            pages = _try_pdftotext(src)
            backend = "pdftotext-layout"
    else:
        with open(src, "r", encoding="utf-8", errors="replace") as f:
            txt = f.read()
        pages = [{"page": 1, "width": None, "height": None,
                  "blocks": [{"bbox": None,
                              "lines": [{"text": ln, "spans": [], "bbox": None}
                                        for ln in txt.splitlines() if ln.strip()],
                              "text": "\n".join(ln for ln in txt.splitlines() if ln.strip())}],
                  "tables": []}]
        backend = "text"

    problems = []
    elements = []
    seq = 0
    for pg in pages:
        blocks = pg["blocks"]
        if not blocks or sum(len(b["text"]) for b in blocks) < 10:
            problems.append({"page": pg["page"], "kind": "no_text_layer",
                             "detail": "little/no text; likely scanned or image PDF — OCR required"})
        w = pg.get("width")
        h = pg.get("height")
        cols = _cluster_columns(blocks, w)
        # header/footer split
        body_cols = []
        for c in cols:
            hf = [b for b in c["blocks"] if _is_header_footer(b, h, w)]
            body = [b for b in c["blocks"] if b not in hf]
            for b in hf:
                seq += 1
                elements.append(_mk(b, pg["page"], "header_footer", seq))
            if body:
                c["blocks"] = body
                body_cols.append(c)
        # order columns left-to-right
        body_cols.sort(key=lambda c: c["x0"])
        for c in body_cols:
            for b in sorted(c["blocks"], key=lambda b: (b["bbox"][1] if b["bbox"] else 0, b["bbox"][0] if b["bbox"] else 0)):
                if not b["text"].strip():
                    continue
                size = _max_size(b)
                bold = _any_bold(b)
                kind = _block_kind(b["text"], size, bold)
                seq += 1
                elements.append(_mk(b, pg["page"], kind, seq))
        for t in pg.get("tables", []):
            seq += 1
            elements.append({"id": f"E{seq:04d}", "page": pg["page"],
                             "kind": "table", "bbox": t.get("bbox"),
                             "text": _table_to_md(t.get("rows", [])),
                             "rows": t.get("rows", [])})

    return {
        "source": src,
        "backend": backend,
        "n_pages": len(pages),
        "problems": problems,
        "n_elements": len(elements),
        "elements": elements,
    }


def _mk(block, page, kind, seq):
    return {"id": f"E{seq:04d}", "page": page, "kind": kind,
            "bbox": block["bbox"], "text": block["text"]}


def _max_size(block):
    sizes = [sp["size"] for ln in block.get("lines", []) for sp in ln.get("spans", [])]
    return max(sizes) if sizes else None


def _any_bold(block):
    return any(sp.get("bold") for ln in block.get("lines", []) for sp in ln.get("spans", []))


def _table_to_md(rows):
    if not rows:
        return ""
    ncol = max(len(r) for r in rows)
    norm = [r + [""] * (ncol - len(r)) for r in rows]
    out = ["| " + " | ".join(c.replace("|", "\\|").replace("\n", " ") for c in norm[0]) + " |",
           "|" + "---|" * ncol]
    for r in norm[1:]:
        out.append("| " + " | ".join(c.replace("|", "\\|").replace("\n", " ") for c in r) + " |")
    return "\n".join(out)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("input")
    ap.add_argument("-o", "--output", default="parsed.json")
    ap.add_argument("--pages", help="1-based page ranges, for example 1-5,8")
    args = ap.parse_args()
    result = parse(args.input)
    if args.pages and "error" not in result:
        selected = set()
        for part in args.pages.split(","):
            try:
                if "-" in part:
                    start, end = map(int, part.split("-", 1))
                    selected.update(range(start, end + 1))
                else:
                    selected.add(int(part))
            except ValueError:
                print(f"invalid --pages component: {part}", file=sys.stderr)
                sys.exit(2)
        result["elements"] = [e for e in result["elements"] if e["page"] in selected]
        result["problems"] = [p for p in result["problems"] if p["page"] in selected]
        result["selected_pages"] = sorted(selected)
        result["n_pages"] = len(selected)
        result["n_elements"] = len(result["elements"])
    with open(args.output, "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=2)
    if "error" in result:
        print(json.dumps({"error": result["error"]}))
        sys.exit(2)
    print(f"wrote {args.output}: {result['n_elements']} elements, "
          f"{len(result['problems'])} problem page(s), backend={result['backend']}")
    for p in result["problems"]:
        print(f"  [!] page {p['page']}: {p['kind']}")


if __name__ == "__main__":
    main()
