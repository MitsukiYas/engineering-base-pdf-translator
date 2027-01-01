#!/usr/bin/env python3
"""
Deterministic PDF Chapter & Chunk Slicer for LLM-Assisted Obsidian Translation.

No API calls, no AI dependencies — uses PyMuPDF (fitz) to:
  1. `toc`    : Inspect embedded PDF bookmarks/chapters and detect digital vs. scanned text.
  2. `slice`  : Split selected chapters or custom page ranges into small LLM-friendly chunks
                (mini-PDFs and/or rendered PNGs) with a manifest & checklist for Claude Code / Antigravity.
  3. `crop`   : (Optional) Crop a rectangular diagram/figure region from a PDF page into a crisp PNG.
  4. `status` : Check translation progress in `translated/` and refresh MANIFEST.md checkboxes.
  5. `merge`  : Deterministically stitch translated chunk Markdown files back into clean Obsidian notes.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable

try:
    import pymupdf as fitz  # PyMuPDF
except ImportError:
    try:
        import fitz  # type: ignore[no-redef]
    except ImportError as exc:
        print(
            "Error: PyMuPDF is required. Install it with: pip install pymupdf",
            file=sys.stderr,
        )
        raise SystemExit(1) from exc


# ---------------------------------------------------------------------------
# Data models
# ---------------------------------------------------------------------------


@dataclass
class TocEntry:
    id: int
    level: int
    title: str
    start_page: int  # 1-based inclusive
    end_page: int    # 1-based inclusive

    @property
    def page_count(self) -> int:
        return self.end_page - self.start_page + 1


@dataclass
class ChunkRecord:
    chunk_id: str
    index: int
    start_page: int
    end_page: int
    page_count: int
    text_status: str
    avg_chars_per_page: float
    pdf_file: str | None
    png_files: list[str]
    target_md: str
    extract_dir: str | None = None


@dataclass
class SectionRecord:
    section_id: str
    title: str
    slug: str
    dir_name: str
    start_page: int
    end_page: int
    page_count: int
    chunks: list[ChunkRecord]


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def slugify(text: str, max_len: int = 55) -> str:
    """Create a Windows-safe, readable filename/directory slug."""
    cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "", text)
    cleaned = re.sub(r"[^A-Za-z0-9]+", "_", cleaned).strip("_").lower()
    if not cleaned:
        cleaned = "untitled"
    return cleaned[:max_len].rstrip("_") or "untitled"


def parse_int_selection(spec: str) -> list[int]:
    """Parse specs like '1,3,5-7' into a deduplicated, ordered list of ints."""
    result: list[int] = []
    seen: set[int] = set()
    for part in spec.split(","):
        part = part.strip()
        if not part:
            continue
        if "-" in part:
            bounds = part.split("-", 1)
            start, end = int(bounds[0].strip()), int(bounds[1].strip())
            if end < start:
                raise ValueError(f"Invalid range '{part}': end < start")
            items: Iterable[int] = range(start, end + 1)
        else:
            items = [int(part)]
        for item in items:
            if item not in seen:
                seen.add(item)
                result.append(item)
    return result


def parse_page_ranges(spec: str, total_pages: int) -> list[tuple[int, int]]:
    """Parse page range specs like '15-42,60-75,90' into 1-based (start, end) tuples."""
    ranges: list[tuple[int, int]] = []
    for part in spec.split(","):
        part = part.strip()
        if not part:
            continue
        if "-" in part:
            s_str, e_str = part.split("-", 1)
            start = int(s_str.strip())
            end = int(e_str.strip()) if e_str.strip() else total_pages
        else:
            start = end = int(part)
        if start < 1 or end < start or end > total_pages:
            raise ValueError(
                f"Page range '{part}' is out of bounds (PDF has 1..{total_pages})."
            )
        ranges.append((start, end))
    if not ranges:
        raise ValueError("No valid page ranges provided.")
    return ranges


def extract_toc_entries(doc: fitz.Document) -> list[TocEntry]:
    """Extract normalized TOC entries with computed 1-based start/end pages."""
    raw_toc = doc.get_toc(simple=True)
    total_pages = doc.page_count
    valid_raw: list[tuple[int, str, int]] = []
    for level, title, page in raw_toc:
        if page < 1 or page > total_pages:
            continue
        valid_raw.append((int(level), str(title).strip() or "Untitled", int(page)))

    entries: list[TocEntry] = []
    for i, (level, title, start_page) in enumerate(valid_raw):
        end_page = total_pages
        for j in range(i + 1, len(valid_raw)):
            next_level, _, next_page = valid_raw[j]
            if next_level <= level:
                if next_page > start_page:
                    end_page = next_page - 1
                else:
                    end_page = start_page
                break
        entries.append(
            TocEntry(
                id=i + 1,
                level=level,
                title=title,
                start_page=start_page,
                end_page=max(start_page, min(end_page, total_pages)),
            )
        )
    return entries


def assess_text_layer(doc: fitz.Document, start_page: int, end_page: int) -> tuple[str, float]:
    """Classify a 1-based page range as digital vs. scanned/low-text."""
    char_counts: list[int] = []
    for pno in range(start_page - 1, end_page):
        text = doc[pno].get_text("text").strip()
        char_counts.append(len(text))
    avg_chars = sum(char_counts) / max(1, len(char_counts))
    if avg_chars < 40:
        return "scanned_or_low_text", round(avg_chars, 1)
    if avg_chars < 200:
        return "sparse_text_or_diagrams", round(avg_chars, 1)
    return "digital_text", round(avg_chars, 1)


def sample_document_text_status(doc: fitz.Document, sample_size: int = 12) -> tuple[str, float]:
    """Quickly sample evenly spaced pages to determine if a PDF is scanned or digital."""
    total = doc.page_count
    if total == 0:
        return "empty", 0.0
    step = max(1, total // sample_size)
    pages = list(range(0, total, step))[:sample_size]
    counts = [len(doc[p].get_text("text").strip()) for p in pages]
    avg_chars = sum(counts) / len(counts)
    if avg_chars < 40:
        return "scanned_or_low_text", round(avg_chars, 1)
    if avg_chars < 200:
        return "sparse_text_or_diagrams", round(avg_chars, 1)
    return "digital_text", round(avg_chars, 1)


def build_chunk_ranges(
    start_page: int, end_page: int, chunk_size: int, overlap: int
) -> list[tuple[int, int]]:
    """Split [start_page, end_page] into (c_start, c_end) 1-based ranges."""
    if chunk_size < 1:
        raise ValueError("--chunk-size must be >= 1")
    if overlap < 0 or overlap >= chunk_size:
        raise ValueError("--overlap must satisfy 0 <= overlap < chunk-size")

    step = chunk_size - overlap
    chunks: list[tuple[int, int]] = []
    cur = start_page
    while cur <= end_page:
        c_end = min(cur + chunk_size - 1, end_page)
        chunks.append((cur, c_end))
        if c_end >= end_page:
            break
        cur += step
    return chunks


def _rect_to_norm(rect: fitz.Rect, pr: fitz.Rect) -> tuple[float, float, float, float]:
    w = max(1e-6, pr.width)
    h = max(1e-6, pr.height)
    x0 = max(0.0, min(1.0, (rect.x0 - pr.x0) / w))
    y0 = max(0.0, min(1.0, (rect.y0 - pr.y0) / h))
    x1 = max(0.0, min(1.0, (rect.x1 - pr.x0) / w))
    y1 = max(0.0, min(1.0, (rect.y1 - pr.y0) / h))
    return (round(x0, 4), round(y0, 4), round(x1, 4), round(y1, 4))


def _rects_overlap_ratio(a: fitz.Rect, b: fitz.Rect) -> float:
    inter = a & b
    if inter.is_empty:
        return 0.0
    area_a = max(1e-6, a.width * a.height)
    return (inter.width * inter.height) / area_a


_MATH_FONT_RE = re.compile(
    r"(symbol|cmmi|cmsy|cmex|msam|msbm|math|mt\s*extra|euclid|stix|latinmodernmath)",
    re.IGNORECASE,
)


def _estimate_chunk_body_size(doc: fitz.Document, c_start: int, c_end: int) -> float:
    """Estimate dominant body font size (pt) across a chunk weighted by character count."""
    size_weights: dict[float, int] = {}
    for pno in range(c_start, c_end + 1):
        try:
            d = doc[pno - 1].get_text("dict")
        except Exception:
            continue
        for blk in d.get("blocks", []):
            if blk.get("type") != 0:
                continue
            for line in blk.get("lines", []):
                for sp in line.get("spans", []):
                    txt = sp.get("text", "").strip()
                    if not txt:
                        continue
                    sz = round(float(sp.get("size", 10.0)) * 2.0) / 2.0
                    if 5.0 <= sz <= 24.0:
                        size_weights[sz] = size_weights.get(sz, 0) + len(txt)
    if not size_weights:
        return 10.0
    return max(size_weights.items(), key=lambda kv: kv[1])[0]


def _sort_text_blocks_reading_order(
    blocks: list[dict], page_width: float, table_rects: list[fitz.Rect] | None = None
) -> tuple[list[dict], bool]:
    """Order text blocks in reading order, handling 2-column layouts cleanly."""
    if not blocks or page_width <= 0:
        return blocks, False

    t_rects = table_rects or []

    def _in_table(b: dict) -> bool:
        br = fitz.Rect(b["bbox"])
        return any(_rects_overlap_ratio(br, tr) > 0.5 for tr in t_rects)

    mid = page_width * 0.5
    left_narrow = [
        b for b in blocks
        if not _in_table(b)
        and b["bbox"][2] <= mid + page_width * 0.03
        and (b["bbox"][2] - b["bbox"][0]) < page_width * 0.52
    ]
    right_narrow = [
        b for b in blocks
        if not _in_table(b)
        and b["bbox"][0] >= mid - page_width * 0.03
        and (b["bbox"][2] - b["bbox"][0]) < page_width * 0.52
    ]

    is_two_col = len(left_narrow) >= 2 and len(right_narrow) >= 2
    if not is_two_col:
        return sorted(blocks, key=lambda b: (round(b["bbox"][1], 1), round(b["bbox"][0], 1))), False

    # Partition into full-width bands vs. 2-column bands separated by full-width blocks
    full_blocks = [b for b in blocks if b not in left_narrow and b not in right_narrow]
    full_blocks.sort(key=lambda b: b["bbox"][1])

    def _col_key(b: dict) -> tuple[int, float, float]:
        col = 0 if (b["bbox"][0] + b["bbox"][2]) * 0.5 < mid else 1
        return (col, round(b["bbox"][1], 1), round(b["bbox"][0], 1))

    ordered: list[dict] = []
    remaining_col = [b for b in blocks if b in left_narrow or b in right_narrow]
    y_cursor = -1e9
    for fb in full_blocks:
        fb_top = fb["bbox"][1]
        band = [b for b in remaining_col if y_cursor <= b["bbox"][1] < fb_top]
        band.sort(key=_col_key)
        ordered.extend(band)
        ordered.append(fb)
        y_cursor = fb_top
    tail = [b for b in remaining_col if b["bbox"][1] >= y_cursor]
    tail.sort(key=_col_key)
    ordered.extend(tail)
    return ordered, True


def _format_structured_line(
    line: dict, body_size: float, allow_heading: bool = True
) -> tuple[str, int, int]:
    """Render a PyMuPDF line dict with bold, superscript/subscript, and heading hints."""
    spans = [sp for sp in line.get("spans", []) if sp.get("text", "")]
    if not spans:
        return "", 0, 0

    math_span_count = 0
    suspect_glyph_count = 0

    # Compute dominant (body) size & vertical midpoint for this line
    non_ws = [sp for sp in spans if sp.get("text", "").strip()]
    if not non_ws:
        return "", 0, 0
    line_main_size = max(float(sp.get("size", body_size)) for sp in non_ws)
    main_spans = [sp for sp in non_ws if float(sp.get("size", body_size)) >= line_main_size * 0.88]
    ref_y_mid = (
        sum((sp["bbox"][1] + sp["bbox"][3]) * 0.5 for sp in main_spans) / len(main_spans)
        if main_spans
        else (line["bbox"][1] + line["bbox"][3]) * 0.5
    )

    parts: list[str] = []
    total_chars = 0
    bold_chars = 0
    weighted_size = 0.0

    for sp in spans:
        txt = sp.get("text", "")
        sz = float(sp.get("size", body_size))
        flags = int(sp.get("flags", 0))
        font = str(sp.get("font", ""))
        stripped = txt.strip()

        if stripped:
            total_chars += len(stripped)
            weighted_size += sz * len(stripped)
            if (flags & 16) or ("bold" in font.lower()):
                bold_chars += len(stripped)
            if _MATH_FONT_RE.search(font):
                math_span_count += 1
            if "\ufffd" in txt or any(0xE000 <= ord(ch) <= 0xF8FF for ch in txt):
                suspect_glyph_count += 1

        if not stripped:
            parts.append(txt)
            continue

        # Detect superscript / subscript only when sibling normal-sized spans exist on the same line
        sp_y_mid = (sp["bbox"][1] + sp["bbox"][3]) * 0.5
        is_smaller = sz <= line_main_size * 0.82 and len(main_spans) > 0 and sp not in main_spans
        is_sup = bool(flags & 1) and is_smaller
        is_sub = False
        if is_smaller and not is_sup:
            dy = sp_y_mid - ref_y_mid
            if dy < -line_main_size * 0.16:
                is_sup = True
            elif dy > line_main_size * 0.16:
                is_sub = True

        if is_sup:
            lead = txt[: len(txt) - len(txt.lstrip())]
            trail = txt[len(txt.rstrip()) :]
            parts.append(f"{lead}^{{{stripped}}}{trail}")
        elif is_sub:
            lead = txt[: len(txt) - len(txt.lstrip())]
            trail = txt[len(txt.rstrip()) :]
            parts.append(f"{lead}_{{{stripped}}}{trail}")
        else:
            parts.append(txt)

    rendered = "".join(parts).strip()
    if not rendered:
        return "", math_span_count, suspect_glyph_count

    avg_size = weighted_size / max(1, total_chars)
    is_mostly_bold = total_chars > 0 and (bold_chars / total_chars) >= 0.75

    # Heading hints based on font size relative to chunk body size (skip inside tables)
    if allow_heading and len(rendered) <= 140:
        if avg_size >= body_size * 1.45:
            rendered = f"# {rendered}"
        elif avg_size >= body_size * 1.24:
            rendered = f"## {rendered}"
        elif avg_size >= body_size * 1.12 or (is_mostly_bold and avg_size >= body_size * 1.04 and len(rendered) <= 90):
            rendered = f"### {rendered}"

    return rendered, math_span_count, suspect_glyph_count


def _extract_structured_page_text(
    page: fitz.Page, body_size: float, table_rects: list[fitz.Rect] | None = None
) -> tuple[str, list[str]]:
    """Extract reading-order text with heading and super/subscript hints (zero-token draft aid)."""
    try:
        d = page.get_text("dict")
    except Exception:
        return page.get_text("text").rstrip(), []

    t_rects = table_rects or []
    text_blocks = [b for b in d.get("blocks", []) if b.get("type") == 0]
    ordered_blocks, is_two_col = _sort_text_blocks_reading_order(
        text_blocks, page.rect.width, t_rects
    )

    out_blocks: list[str] = []
    math_spans = 0
    suspect_glyphs = 0

    for blk in ordered_blocks:
        line_texts: list[str] = []
        for line in blk.get("lines", []):
            lr = fitz.Rect(line["bbox"])
            in_table = any(_rects_overlap_ratio(lr, tr) > 0.5 for tr in t_rects)
            txt, m_cnt, s_cnt = _format_structured_line(
                line, body_size, allow_heading=not in_table
            )
            math_spans += m_cnt
            suspect_glyphs += s_cnt
            if txt:
                line_texts.append(txt)
        if line_texts:
            out_blocks.append("\n".join(line_texts))

    hints: list[str] = []
    if is_two_col:
        hints.append("2-column layout")
    if math_spans > 0:
        hints.append(f"{math_spans} math/symbol spans (verify symbols on PNG)")
    if suspect_glyphs > 0:
        hints.append(f"{suspect_glyphs} PUA/replacement glyphs (verify on PNG)")

    return "\n\n".join(out_blocks).rstrip(), hints


def extract_chunk_packet(
    doc: fitz.Document,
    c_start: int,
    c_end: int,
    extract_dir: Path,
) -> dict[str, int]:
    """Deterministically pre-extract structured text, PyMuPDF tables, and figure bounding boxes."""
    extract_dir.mkdir(parents=True, exist_ok=True)
    text_parts: list[str] = []
    table_parts: list[str] = []
    boxes_by_page: dict[str, list[dict]] = {}
    total_tables = 0
    total_figures = 0
    body_size = _estimate_chunk_body_size(doc, c_start, c_end)

    for pno in range(c_start, c_end + 1):
        page = doc[pno - 1]
        pr = page.rect

        # 1. Pre-extracted tables via PyMuPDF find_tables() (run first so text hints know table rects)
        table_rects: list[fitz.Rect] = []
        try:
            tf = page.find_tables()
            tables = list(tf.tables) if tf else []
        except Exception:
            tables = []

        for t_idx, tab in enumerate(tables, start=1):
            total_tables += 1
            t_rect = fitz.Rect(tab.bbox)
            table_rects.append(t_rect)
            nx0, ny0, nx1, ny1 = _rect_to_norm(t_rect, pr)
            norm_str = f"{nx0:.4f},{ny0:.4f},{nx1:.4f},{ny1:.4f}"
            try:
                md_table = tab.to_markdown().strip()
            except Exception:
                md_table = "*(table extraction failed; inspect page PNG)*"
            table_parts.append(
                f"### Page {pno} — Table {t_idx} ({tab.row_count}×{tab.col_count}, norm_box: `{norm_str}`)\n\n"
                f"{md_table}\n"
            )

        # 2. Reading-order structured digital text (with heading & sup/sub hints)
        page_txt, page_hints = _extract_structured_page_text(page, body_size, table_rects)
        hint_line = f"[HINTS: {' | '.join(page_hints)}]\n" if page_hints else ""
        text_parts.append(f"=== PAGE {pno} ===\n{hint_line}{page_txt}\n")

        # 3. Candidate figure bounding boxes (raster images + vector clusters)
        candidates: list[dict] = []
        seen_rects: list[fitz.Rect] = []

        # 3a. Embedded raster images
        try:
            for img_info in page.get_images(full=True):
                xref = img_info[0]
                for r in page.get_image_rects(xref):
                    if r.width < 40 or r.height < 30:
                        continue
                    nx0, ny0, nx1, ny1 = _rect_to_norm(r, pr)
                    # Filter full-page background raster overlays (common in textbooks)
                    if (nx1 - nx0) > 0.94 and (ny1 - ny0) > 0.90:
                        continue
                    if ny1 < 0.08 or ny0 > 0.93:
                        continue
                    if any(_rects_overlap_ratio(r, s) > 0.85 for s in seen_rects):
                        continue
                    seen_rects.append(r)
                    candidates.append(
                        {
                            "kind": "raster_image",
                            "crop_box": f"{nx0:.4f},{ny0:.4f},{nx1:.4f},{ny1:.4f}",
                            "pt_box": [round(r.x0, 1), round(r.y0, 1), round(r.x1, 1), round(r.y1, 1)],
                            "width_pt": round(r.width, 1),
                            "height_pt": round(r.height, 1),
                            "overlaps_table": any(_rects_overlap_ratio(r, tr) > 0.5 for tr in table_rects),
                        }
                    )
        except Exception:
            pass

        # 3b. Vector drawing clusters (schematics, curves, footprints, mechanical drawings)
        try:
            clusters = page.cluster_drawings()
        except Exception:
            clusters = []

        for r in clusters:
            if r.width < 50 or r.height < 40:
                continue
            nx0, ny0, nx1, ny1 = _rect_to_norm(r, pr)
            if (nx1 - nx0) > 0.94 and (ny1 - ny0) > 0.90:
                continue
            if ny1 < 0.08 or ny0 > 0.93:
                continue
            if any(_rects_overlap_ratio(r, s) > 0.85 for s in seen_rects):
                continue
            seen_rects.append(r)
            candidates.append(
                {
                    "kind": "vector_cluster",
                    "crop_box": f"{nx0:.4f},{ny0:.4f},{nx1:.4f},{ny1:.4f}",
                    "pt_box": [round(r.x0, 1), round(r.y0, 1), round(r.x1, 1), round(r.y1, 1)],
                    "width_pt": round(r.width, 1),
                    "height_pt": round(r.height, 1),
                    "overlaps_table": any(_rects_overlap_ratio(r, tr) > 0.5 for tr in table_rects),
                }
            )

        candidates.sort(key=lambda c: (c["pt_box"][1], c["pt_box"][0]))
        boxes_by_page[str(pno)] = candidates
        total_figures += len(candidates)

    (extract_dir / "raw_text.txt").write_text("\n".join(text_parts), encoding="utf-8")
    (extract_dir / "detected_tables.md").write_text(
        "\n".join(table_parts)
        if table_parts
        else "*(No tables detected by PyMuPDF in this chunk.)*\n",
        encoding="utf-8",
    )
    (extract_dir / "figure_boxes.json").write_text(
        json.dumps(
            {
                "pages": f"{c_start}-{c_end}",
                "note": "Use `crop_box` directly with `pdf_slicer.py crop <pdf> --page <N> --box <crop_box> --dpi 250 -o <out.png>`.",
                "by_page": boxes_by_page,
            },
            indent=2,
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    return {"tables": total_tables, "figures": total_figures}


def render_manifest_md(manifest: dict, root_dir: Path) -> str:
    """Render an agent-friendly MANIFEST.md checklist with live completion status."""
    lines: list[str] = [
        f"# PDF Translation Manifest: `{manifest['source_pdf']}`",
        "",
        f"- **Source PDF:** `{manifest['source_pdf_path']}`",
        f"- **Total PDF Pages:** {manifest['total_pages']}",
        f"- **Chunk Size:** {manifest['chunk_size']} pages (overlap: {manifest['overlap']})",
        f"- **Chunk Format:** `{manifest['format']}`"
        + (f" ({manifest['dpi']} DPI)" if manifest["format"] in ("png", "both") else ""),
        f"- **Generated:** {manifest['created_at']}",
        "",
        "> **Workflow:** Translate each chunk listed below into its target Markdown path under `translated/`.",
        "> When done (or partially done), run `python pdf_slicer.py status <dir>` or `python pdf_slicer.py merge <dir>`.",
        "",
    ]

    total_chunks = 0
    done_chunks = 0
    for sec in manifest["sections"]:
        for ch in sec["chunks"]:
            total_chunks += 1
            if (root_dir / ch["target_md"]).exists():
                done_chunks += 1

    lines.append(f"## Progress: {done_chunks} / {total_chunks} chunks translated")
    lines.append("")

    for sec in manifest["sections"]:
        lines.append(
            f"### {sec['section_id']} — {sec['title']} (p. {sec['start_page']}–{sec['end_page']}, {sec['page_count']} pages)"
        )
        lines.append(f"- **Assets dir (for cropped figures):** `{sec['dir_name']}/assets/` (reference in Markdown as `assets/<filename>.png`)")
        lines.append("")
        for ch in sec["chunks"]:
            exists = (root_dir / ch["target_md"]).exists()
            box = "x" if exists else " "
            inputs: list[str] = []
            if ch["pdf_file"]:
                inputs.append(f"`{ch['pdf_file']}`")
            if ch["png_files"]:
                inputs.append(f"{len(ch['png_files'])} PNGs (`{ch['png_files'][0]}` .. `{ch['png_files'][-1]}`)")
            if ch.get("extract_dir"):
                inputs.append(f"extract (`{ch['extract_dir']}/`)")
            input_str = " + ".join(inputs)
            lines.append(
                f"- [{box}] **{ch['chunk_id']}** (p. {ch['start_page']}–{ch['end_page']}, `{ch['text_status']}`) "
                f"-> Input: {input_str} | Output: `{ch['target_md']}`"
            )
        lines.append("")

    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Subcommand: toc
# ---------------------------------------------------------------------------


def cmd_toc(args: argparse.Namespace) -> int:
    pdf_path = Path(args.pdf).resolve()
    if not pdf_path.exists():
        print(f"Error: File not found: {pdf_path}", file=sys.stderr)
        return 1

    with fitz.open(pdf_path) as doc:
        text_status, avg_chars = sample_document_text_status(doc)
        entries = extract_toc_entries(doc)

        print(f"File:        {pdf_path.name}")
        print(f"Pages:       {doc.page_count}")
        print(f"Text layer:  {text_status} (avg ~{avg_chars} chars/page sampled)")
        if text_status == "scanned_or_low_text":
            print("Hint:        This PDF looks scanned; prefer `--format png` or `--format both` when slicing.")
        print()

        if not entries:
            print("No embedded TOC/bookmarks found in this PDF.")
            print("Use `--pages START-END` (e.g., `--pages 15-42,60-85`) or `--all` with `slice`.")
            return 0

        filtered = [
            e for e in entries if args.max_level is None or e.level <= args.max_level
        ]
        print(f"{'ID':>4}  {'Lvl':>3}  {'Pages':<13}  {'Count':>5}  Title")
        print("-" * 78)
        for e in filtered:
            indent = "  " * (e.level - 1)
            page_span = f"p. {e.start_page}-{e.end_page}"
            print(f"{e.id:>4}  {e.level:>3}  {page_span:<13}  {e.page_count:>5}  {indent}{e.title}")

        print()
        print(
            f"Showing {len(filtered)} of {len(entries)} TOC entries. "
            "Pass IDs to `slice --chapters ...` or use `--all-chapters --level N`."
        )
    return 0


# ---------------------------------------------------------------------------
# Subcommand: slice
# ---------------------------------------------------------------------------


def cmd_slice(args: argparse.Namespace) -> int:
    pdf_path = Path(args.pdf).resolve()
    if not pdf_path.exists():
        print(f"Error: File not found: {pdf_path}", file=sys.stderr)
        return 1

    with fitz.open(pdf_path) as doc:
        total_pages = doc.page_count
        toc_entries = extract_toc_entries(doc)
        toc_by_id = {e.id: e for e in toc_entries}

        # Determine target sections: list of (section_id, title, start_page, end_page)
        selected_sections: list[tuple[str, str, int, int]] = []

        if args.chapters:
            if not toc_entries:
                print(
                    "Error: PDF has no embedded TOC. Use `--pages START-END` or `--all` instead.",
                    file=sys.stderr,
                )
                return 1
            ids = parse_int_selection(args.chapters)
            for idx, toc_id in enumerate(ids, start=1):
                if toc_id not in toc_by_id:
                    print(
                        f"Error: TOC ID {toc_id} not found (valid range: 1..{len(toc_entries)}).",
                        file=sys.stderr,
                    )
                    return 1
                entry = toc_by_id[toc_id]
                selected_sections.append(
                    (f"sec_{idx:02d}_toc{entry.id}", entry.title, entry.start_page, entry.end_page)
                )

        elif args.all_chapters:
            if not toc_entries:
                print(
                    "Error: PDF has no embedded TOC. Use `--pages START-END` or `--all` instead.",
                    file=sys.stderr,
                )
                return 1
            level_entries = [e for e in toc_entries if e.level == args.level]
            if not level_entries:
                available = sorted({e.level for e in toc_entries})
                print(
                    f"Error: No TOC entries at level {args.level}. Available levels: {available}",
                    file=sys.stderr,
                )
                return 1
            for idx, entry in enumerate(level_entries, start=1):
                selected_sections.append(
                    (f"ch_{idx:02d}", entry.title, entry.start_page, entry.end_page)
                )

        elif args.pages:
            ranges = parse_page_ranges(args.pages, total_pages)
            for idx, (s, e) in enumerate(ranges, start=1):
                selected_sections.append(
                    (f"range_{idx:02d}", f"Pages {s}-{e}", s, e)
                )

        elif args.all:
            selected_sections.append(("full", pdf_path.stem, 1, total_pages))

        else:
            print(
                "Error: Specify one of `--chapters`, `--all-chapters`, `--pages`, or `--all`.",
                file=sys.stderr,
            )
            return 1

        out_base = Path(args.out).resolve() / slugify(pdf_path.stem)
        out_base.mkdir(parents=True, exist_ok=True)

        pad = max(3, len(str(total_pages)))
        section_records: list[SectionRecord] = []
        scanned_warning = False

        for idx, (sec_id, title, start_page, end_page) in enumerate(selected_sections, start=1):
            slug = slugify(title)
            dir_name = f"{idx:02d}_{slug}"
            sec_dir = out_base / dir_name
            chunks_dir = sec_dir / "chunks"
            translated_dir = sec_dir / "translated"
            assets_dir = sec_dir / "assets"
            chunks_dir.mkdir(parents=True, exist_ok=True)
            translated_dir.mkdir(parents=True, exist_ok=True)
            assets_dir.mkdir(parents=True, exist_ok=True)

            chunk_ranges = build_chunk_ranges(
                start_page, end_page, args.chunk_size, args.overlap
            )
            chunk_records: list[ChunkRecord] = []

            for c_idx, (c_start, c_end) in enumerate(chunk_ranges, start=1):
                chunk_id = f"chunk_{c_idx:03d}_p{c_start:0{pad}d}-{c_end:0{pad}d}"
                text_status, avg_chars = assess_text_layer(doc, c_start, c_end)
                if text_status == "scanned_or_low_text":
                    scanned_warning = True

                pdf_rel: str | None = None
                png_rels: list[str] = []

                if args.format in ("pdf", "both"):
                    chunk_pdf_path = chunks_dir / f"{chunk_id}.pdf"
                    sub_doc = fitz.open()
                    sub_doc.insert_pdf(doc, from_page=c_start - 1, to_page=c_end - 1)
                    sub_doc.save(chunk_pdf_path, garbage=3, deflate=True)
                    sub_doc.close()
                    pdf_rel = chunk_pdf_path.relative_to(out_base).as_posix()

                if args.format in ("png", "both"):
                    png_dir = chunks_dir / chunk_id
                    png_dir.mkdir(parents=True, exist_ok=True)
                    zoom = args.dpi / 72.0
                    matrix = fitz.Matrix(zoom, zoom)
                    for pno in range(c_start, c_end + 1):
                        pix = doc[pno - 1].get_pixmap(matrix=matrix, alpha=False)
                        png_path = png_dir / f"p{pno:0{pad}d}.png"
                        pix.save(png_path)
                        png_rels.append(png_path.relative_to(out_base).as_posix())

                extract_rel: str | None = None
                if args.with_extract:
                    extract_dir = sec_dir / "extract" / chunk_id
                    extract_chunk_packet(doc, c_start, c_end, extract_dir)
                    extract_rel = extract_dir.relative_to(out_base).as_posix()

                target_md_rel = (translated_dir / f"{chunk_id}.md").relative_to(out_base).as_posix()

                chunk_records.append(
                    ChunkRecord(
                        chunk_id=chunk_id,
                        index=c_idx,
                        start_page=c_start,
                        end_page=c_end,
                        page_count=c_end - c_start + 1,
                        text_status=text_status,
                        avg_chars_per_page=avg_chars,
                        pdf_file=pdf_rel,
                        png_files=png_rels,
                        target_md=target_md_rel,
                        extract_dir=extract_rel,
                    )
                )

            sec_rec = SectionRecord(
                section_id=sec_id,
                title=title,
                slug=slug,
                dir_name=dir_name,
                start_page=start_page,
                end_page=end_page,
                page_count=end_page - start_page + 1,
                chunks=chunk_records,
            )
            section_records.append(sec_rec)

            # Save per-section manifest for standalone section merging
            (sec_dir / "section_manifest.json").write_text(
                json.dumps(
                    {
                        "source_pdf": pdf_path.name,
                        "source_pdf_path": str(pdf_path),
                        "section": asdict(sec_rec),
                    },
                    indent=2,
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )

        manifest = {
            "source_pdf": pdf_path.name,
            "source_pdf_path": str(pdf_path),
            "total_pages": total_pages,
            "chunk_size": args.chunk_size,
            "overlap": args.overlap,
            "format": args.format,
            "dpi": args.dpi,
            "created_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "sections": [asdict(s) for s in section_records],
        }

        manifest_json_path = out_base / "manifest.json"
        manifest_md_path = out_base / "MANIFEST.md"
        manifest_json_path.write_text(
            json.dumps(manifest, indent=2, ensure_ascii=False), encoding="utf-8"
        )
        manifest_md_path.write_text(
            render_manifest_md(manifest, out_base), encoding="utf-8"
        )

        total_chunks = sum(len(s.chunks) for s in section_records)
        print(f"Sliced '{pdf_path.name}' -> {out_base}")
        print(f"Sections: {len(section_records)} | Total chunks: {total_chunks} | Format: {args.format}")
        print(f"Manifest: {manifest_md_path}")
        if scanned_warning and args.format == "pdf":
            print(
                "Note: Some chunks look scanned/low-text. Consider re-running with `--format png` or `--format both`."
            )
    return 0


# ---------------------------------------------------------------------------
# Subcommand: crop (optional helper for figures/diagrams)
# ---------------------------------------------------------------------------


def cmd_crop(args: argparse.Namespace) -> int:
    pdf_path = Path(args.pdf).resolve()
    if not pdf_path.exists():
        print(f"Error: File not found: {pdf_path}", file=sys.stderr)
        return 1

    try:
        coords = [float(x.strip()) for x in args.box.split(",")]
        if len(coords) != 4:
            raise ValueError
    except ValueError:
        print("Error: --box must be four comma-separated numbers: x0,y0,x1,y1", file=sys.stderr)
        return 1

    x0, y0, x1, y1 = coords
    if x1 <= x0 or y1 <= y0:
        print("Error: --box must satisfy x1 > x0 and y1 > y0", file=sys.stderr)
        return 1

    with fitz.open(pdf_path) as doc:
        if args.page < 1 or args.page > doc.page_count:
            print(
                f"Error: --page {args.page} out of range (PDF has 1..{doc.page_count}).",
                file=sys.stderr,
            )
            return 1

        page = doc[args.page - 1]
        pr = page.rect

        if args.unit == "norm":
            if not (0.0 <= x0 < x1 <= 1.0 and 0.0 <= y0 < y1 <= 1.0):
                print(
                    "Error: With --unit norm, all box coordinates must be within 0.0..1.0.",
                    file=sys.stderr,
                )
                return 1
            pad = max(0.0, args.pad)
            cx0 = max(pr.x0, pr.x0 + (x0 - pad) * pr.width)
            cy0 = max(pr.y0, pr.y0 + (y0 - pad) * pr.height)
            cx1 = min(pr.x1, pr.x0 + (x1 + pad) * pr.width)
            cy1 = min(pr.y1, pr.y0 + (y1 + pad) * pr.height)
        else:
            pad = max(0.0, args.pad)
            cx0 = max(pr.x0, x0 - pad)
            cy0 = max(pr.y0, y0 - pad)
            cx1 = min(pr.x1, x1 + pad)
            cy1 = min(pr.y1, y1 + pad)

        clip = fitz.Rect(cx0, cy0, cx1, cy1)
        zoom = args.dpi / 72.0
        pix = page.get_pixmap(matrix=fitz.Matrix(zoom, zoom), clip=clip, alpha=False)

        out_path = Path(args.output).resolve()
        out_path.parent.mkdir(parents=True, exist_ok=True)
        pix.save(out_path)
        print(
            f"Cropped {pdf_path.name} p.{args.page} -> {out_path} ({pix.width}x{pix.height} px @ {args.dpi} DPI)"
        )
    return 0


# ---------------------------------------------------------------------------
# Subcommand: status
# ---------------------------------------------------------------------------


def cmd_status(args: argparse.Namespace) -> int:
    target_dir = Path(args.dir).resolve()
    manifest_path = target_dir / "manifest.json"
    if not manifest_path.exists():
        print(f"Error: manifest.json not found in {target_dir}", file=sys.stderr)
        return 1

    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    total = 0
    done = 0

    for sec in manifest["sections"]:
        sec_done = 0
        sec_total = len(sec["chunks"])
        for ch in sec["chunks"]:
            total += 1
            if (target_dir / ch["target_md"]).exists():
                done += 1
                sec_done += 1
        print(f"- {sec['dir_name']}: {sec_done}/{sec_total} chunks translated ({sec['title']})")

    print(f"\nTotal: {done}/{total} chunks translated.")

    # Refresh MANIFEST.md checkboxes
    (target_dir / "MANIFEST.md").write_text(
        render_manifest_md(manifest, target_dir), encoding="utf-8"
    )
    print(f"Updated: {target_dir / 'MANIFEST.md'}")
    return 0


# ---------------------------------------------------------------------------
# Subcommand: merge
# ---------------------------------------------------------------------------


def merge_section(
    root_dir: Path,
    source_pdf: str,
    sec: dict,
    allow_incomplete: bool,
    output_override: Path | None = None,
) -> tuple[bool, Path | None, list[str]]:
    """Merge translated chunk Markdown files for a single section."""
    missing: list[str] = []
    parts: list[str] = []

    for ch in sec["chunks"]:
        md_path = root_dir / ch["target_md"]
        if not md_path.exists():
            missing.append(ch["chunk_id"])
            if allow_incomplete:
                parts.append(
                    f"<!-- MISSING CHUNK: {ch['chunk_id']} (p. {ch['start_page']}-{ch['end_page']}) -->"
                )
            continue

        body = md_path.read_text(encoding="utf-8").strip()
        # Add a non-intrusive chunk boundary comment if not already present
        marker = f"<!-- Source: {source_pdf} | {ch['chunk_id']} (p. {ch['start_page']}-{ch['end_page']}) -->"
        if marker not in body:
            parts.append(f"{marker}\n\n{body}")
        else:
            parts.append(body)

    if missing and not allow_incomplete:
        return False, None, missing

    today = datetime.now().strftime("%Y-%m-%d")
    safe_title = sec["title"].replace('"', "'")
    frontmatter_lines = [
        "---",
        f'title: "{safe_title}"',
        f'source: "{source_pdf}"',
        f'pages: "{sec["start_page"]}-{sec["end_page"]}"',
        f"date_merged: {today}",
        "status: ai-draft",
    ]
    if missing:
        frontmatter_lines.append(f"missing_chunks: {len(missing)}")
    frontmatter_lines.append("---")

    merged_text = "\n".join(frontmatter_lines) + "\n\n" + "\n\n".join(parts) + "\n"

    out_path = output_override or (root_dir / sec["dir_name"] / f"{sec['dir_name']}.md")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(merged_text, encoding="utf-8")
    return True, out_path, missing


def cmd_merge(args: argparse.Namespace) -> int:
    target_dir = Path(args.dir).resolve()

    # Case 1: Single section folder with section_manifest.json
    sec_manifest_path = target_dir / "section_manifest.json"
    if sec_manifest_path.exists():
        data = json.loads(sec_manifest_path.read_text(encoding="utf-8"))
        root_dir = target_dir.parent
        ok, out_path, missing = merge_section(
            root_dir=root_dir,
            source_pdf=data["source_pdf"],
            sec=data["section"],
            allow_incomplete=args.allow_incomplete,
            output_override=Path(args.output).resolve() if args.output else None,
        )
        if not ok:
            print(
                f"Blocked: {len(missing)} chunk(s) missing in '{target_dir.name}': {', '.join(missing[:5])}"
                + (" ..." if len(missing) > 5 else ""),
                file=sys.stderr,
            )
            print("Re-run with `--allow-incomplete` to merge anyway.", file=sys.stderr)
            return 1
        print(f"Merged -> {out_path}" + (f" ({len(missing)} missing)" if missing else ""))
        return 0

    # Case 2: Whole book output folder with manifest.json
    manifest_path = target_dir / "manifest.json"
    if not manifest_path.exists():
        print(
            f"Error: Neither manifest.json nor section_manifest.json found in {target_dir}",
            file=sys.stderr,
        )
        return 1

    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    merged_count = 0
    blocked_count = 0

    for sec in manifest["sections"]:
        ok, out_path, missing = merge_section(
            root_dir=target_dir,
            source_pdf=manifest["source_pdf"],
            sec=sec,
            allow_incomplete=args.allow_incomplete,
        )
        if ok and out_path:
            merged_count += 1
            note = f" ({len(missing)} missing)" if missing else ""
            print(f"[OK]      {out_path}{note}")
        else:
            blocked_count += 1
            print(f"[PENDING] {sec['dir_name']}: missing {len(missing)}/{len(sec['chunks'])} chunks")

    print(f"\nMerged {merged_count} section(s); {blocked_count} incomplete section(s) skipped.")
    return 0 if merged_count > 0 or blocked_count == 0 else 1


# ---------------------------------------------------------------------------
# CLI entrypoint
# ---------------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="pdf_slicer.py",
        description="Deterministic PDF chapter & chunk slicer for LLM-to-Obsidian Markdown translation.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    # toc
    p_toc = sub.add_parser("toc", help="Inspect embedded PDF TOC/bookmarks and page counts.")
    p_toc.add_argument("pdf", help="Path to source PDF file.")
    p_toc.add_argument(
        "--max-level",
        type=int,
        default=None,
        help="Show only TOC entries up to this depth (e.g., 1 or 2).",
    )
    p_toc.set_defaults(func=cmd_toc)

    # slice
    p_slice = sub.add_parser(
        "slice",
        help="Slice selected chapters or page ranges into LLM-sized chunks with a manifest.",
    )
    p_slice.add_argument("pdf", help="Path to source PDF file.")
    sel = p_slice.add_mutually_exclusive_group(required=True)
    sel.add_argument(
        "--chapters",
        help="Comma-separated TOC IDs or ranges from `toc` output (e.g., '2,4,6-8').",
    )
    sel.add_argument(
        "--all-chapters",
        action="store_true",
        help="Slice all TOC entries at `--level` (default level 1).",
    )
    sel.add_argument(
        "--pages",
        help="Custom 1-based page ranges (e.g., '15-42,60-75'). Works without embedded TOC.",
    )
    sel.add_argument(
        "--all",
        action="store_true",
        help="Slice the entire PDF sequentially.",
    )
    p_slice.add_argument(
        "--level",
        type=int,
        default=1,
        help="TOC depth level used with `--all-chapters` (default: 1).",
    )
    p_slice.add_argument(
        "--chunk-size",
        type=int,
        default=4,
        help="Pages per chunk (default: 4 — ideal to avoid LLM output truncation).",
    )
    p_slice.add_argument(
        "--overlap",
        type=int,
        default=0,
        help="Overlapping pages between consecutive chunks (default: 0).",
    )
    p_slice.add_argument(
        "--format",
        choices=("pdf", "png", "both"),
        default="pdf",
        help="Output chunk format: mini-PDFs, per-page PNGs, or both (default: pdf).",
    )
    p_slice.add_argument(
        "--dpi",
        type=int,
        default=130,
        help="Render DPI for reading PNGs when `--format` is `png` or `both` (default: 130; final crops stay 250 DPI).",
    )
    p_slice.add_argument(
        "--with-extract",
        action="store_true",
        help="Pre-extract per-chunk `raw_text.txt`, `detected_tables.md`, and `figure_boxes.json` via PyMuPDF (0 tokens).",
    )
    p_slice.add_argument(
        "-o",
        "--out",
        default="./sliced_output",
        help="Base output directory (default: ./sliced_output).",
    )
    p_slice.set_defaults(func=cmd_slice)

    # crop (optional figure helper)
    p_crop = sub.add_parser(
        "crop",
        help="(Optional) Crop a rectangular diagram/figure region from a PDF page into a crisp PNG.",
    )
    p_crop.add_argument("pdf", help="Path to source PDF (full PDF or a sliced mini-PDF chunk).")
    p_crop.add_argument("--page", type=int, required=True, help="1-based page number inside the given PDF.")
    p_crop.add_argument(
        "--box",
        required=True,
        help="Crop box as x0,y0,x1,y1 (top-left to bottom-right). Default unit is normalized 0..1.",
    )
    p_crop.add_argument(
        "--unit",
        choices=("norm", "pt"),
        default="norm",
        help="Coordinate unit: normalized 0..1 page fraction (norm) or PDF points (pt). Default: norm.",
    )
    p_crop.add_argument(
        "--pad",
        type=float,
        default=0.005,
        help="Extra margin around box in the chosen unit (default: 0.005 for norm).",
    )
    p_crop.add_argument(
        "--dpi",
        type=int,
        default=250,
        help="Output PNG resolution in DPI (default: 250).",
    )
    p_crop.add_argument(
        "-o",
        "--output",
        required=True,
        help="Output PNG file path (e.g., work/book/01_ch1/assets/book_p042_fig2_3.png).",
    )
    p_crop.set_defaults(func=cmd_crop)

    # status
    p_status = sub.add_parser(
        "status",
        help="Check translated chunk progress and refresh MANIFEST.md checkboxes.",
    )
    p_status.add_argument("dir", help="Book output directory containing manifest.json.")
    p_status.set_defaults(func=cmd_status)

    # merge
    p_merge = sub.add_parser(
        "merge",
        help="Stitch translated chunk .md files back into a single Obsidian Markdown note.",
    )
    p_merge.add_argument(
        "dir",
        help="Either a single section directory or the book output directory.",
    )
    p_merge.add_argument(
        "--allow-incomplete",
        action="store_true",
        help="Allow merging even if some chunk .md files are missing (inserts placeholder comments).",
    )
    p_merge.add_argument(
        "-o",
        "--output",
        default=None,
        help="Optional custom output .md path (single-section merge only).",
    )
    p_merge.set_defaults(func=cmd_merge)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
