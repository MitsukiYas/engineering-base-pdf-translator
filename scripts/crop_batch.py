#!/usr/bin/env python3
"""Batch 250-DPI figure crops + one contact sheet for visual verification.

Runs every crop of a chunk in ONE call (via pdf_slicer.py crop, so output is
identical to single crops) and composes the results into labelled contact
sheet(s), so a subagent inspects all crops with one image Read instead of one
Read per crop.

Spec file (JSON list), one entry per crop:
    [
      {"page": 4, "box": "0.08,0.10,0.48,0.38", "out": "slug_p004_fig1.png"},
      {"page": 4, "box": "60,300,520,540", "unit": "pt", "pad": 2, "out": "slug_p004_fig2.png"}
    ]
"out" may be a bare filename (resolved against --assets-dir) or an absolute path.
"unit" (norm|pt) and "pad" are optional and passed through to pdf_slicer crop.

Usage:
    python crop_batch.py <raw_pdf> --spec crops.json --assets-dir <dir> \
        --sheet <work_dir>/crop_sheets/<chunk_id>.png [--dpi 250]

To re-crop a few figures, run again with a spec holding only those entries;
the sheet is rebuilt for just those crops.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

DEFAULT_VAULT_ROOT = Path(
    os.environ.get("ENGINEERING_BASE_VAULT", r"C:\Users\Pedro\Documents\ObsidianEngineeringKB")
)

SHEET_MAX_W = 1560   # stays under the ~1568 px long edge vision models keep at full detail
SHEET_MAX_H = 1560
LABEL_H = 24
GAP = 14
BORDER = 2           # drawn OUTSIDE each crop so clipped edges stay visible
TILE_MAX_W = (SHEET_MAX_W - 3 * GAP) // 2 - 2 * BORDER  # two columns per sheet


def run_crops(pdf: Path, entries: list[dict], assets_dir: Path, dpi: int, pdf_slicer: Path) -> list[Path]:
    outputs: list[Path] = []
    failures = 0
    for i, e in enumerate(entries, 1):
        try:
            page, box, out = int(e["page"]), str(e["box"]), str(e["out"])
        except (KeyError, ValueError, TypeError):
            print(f"ERROR: entry {i} needs page, box, out: {e}", file=sys.stderr)
            failures += 1
            continue
        out_path = Path(out) if Path(out).is_absolute() else assets_dir / out
        out_path.parent.mkdir(parents=True, exist_ok=True)
        cmd = [sys.executable, str(pdf_slicer), "crop", str(pdf), "--page", str(page),
               "--box", box, "--dpi", str(dpi), "-o", str(out_path)]
        if "unit" in e:
            cmd += ["--unit", str(e["unit"])]
        if "pad" in e:
            cmd += ["--pad", str(e["pad"])]
        proc = subprocess.run(cmd, text=True, capture_output=True)
        if proc.returncode != 0 or not out_path.is_file():
            print(f"ERROR: crop {i} ({out_path.name}) failed: {proc.stderr.strip() or proc.stdout.strip()}",
                  file=sys.stderr)
            failures += 1
            continue
        outputs.append(out_path)
        with Image.open(out_path) as im:
            print(f"OK  p{page:<3} {out_path.name}  {im.width}x{im.height}px")
    if failures:
        print(f"{failures} crop(s) failed.", file=sys.stderr)
    return outputs


def build_sheets(crops: list[Path], sheet_path: Path) -> list[Path]:
    try:
        font = ImageFont.load_default(size=18)
    except TypeError:  # Pillow < 10.1
        font = ImageFont.load_default()
    tiles = []
    for p in crops:
        with Image.open(p) as im:
            im = im.convert("RGB")
            scale = min(1.0, TILE_MAX_W / im.width, (SHEET_MAX_H - LABEL_H - 2 * GAP) / im.height)
            tile = im.resize((max(1, int(im.width * scale)), max(1, int(im.height * scale))), Image.LANCZOS)
            tiles.append((p.name, tile, scale))

    # Shelf packing into sheets of at most SHEET_MAX_W x SHEET_MAX_H.
    sheets: list[list[tuple[str, Image.Image, float, int, int]]] = [[]]
    x = y = GAP
    shelf_h = 0
    for name, tile, scale in tiles:
        w = tile.width + 2 * BORDER
        h = tile.height + 2 * BORDER + LABEL_H
        if x + w + GAP > SHEET_MAX_W:          # next shelf
            x, y, shelf_h = GAP, y + shelf_h + GAP, 0
        if y + h + GAP > SHEET_MAX_H and sheets[-1]:   # next sheet
            sheets.append([])
            x, y, shelf_h = GAP, GAP, 0
        sheets[-1].append((name, tile, scale, x, y))
        x += w + GAP
        shelf_h = max(shelf_h, h)

    written: list[Path] = []
    sheet_path.parent.mkdir(parents=True, exist_ok=True)
    for n, items in enumerate(sheets, 1):
        if not items:
            continue
        width = max(ix + t.width + 2 * BORDER for _, t, _, ix, _ in items) + GAP
        height = max(iy + t.height + 2 * BORDER + LABEL_H for _, t, _, _, iy in items) + GAP
        canvas = Image.new("RGB", (width, height), (200, 200, 200))
        draw = ImageDraw.Draw(canvas)
        for name, tile, scale, ix, iy in items:
            draw.text((ix, iy + 2), f"{name}  (shown at {scale:.0%})", fill=(0, 0, 0), font=font)
            top = iy + LABEL_H
            draw.rectangle([ix, top, ix + tile.width + 2 * BORDER - 1, top + tile.height + 2 * BORDER - 1],
                           fill=(220, 0, 0))
            canvas.paste(tile, (ix + BORDER, top + BORDER))
        out = sheet_path if len(sheets) == 1 else sheet_path.with_name(f"{sheet_path.stem}_{n}{sheet_path.suffix}")
        canvas.save(out)
        written.append(out)
    return written


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("pdf", help="Source PDF (read-only, usually under raw/).")
    ap.add_argument("--spec", required=True, help="JSON list of crops (see module docstring).")
    ap.add_argument("--assets-dir", required=True, help="Target note's assets/ directory.")
    ap.add_argument("--sheet", required=True, help="Contact sheet PNG path (keep it outside assets/).")
    ap.add_argument("--dpi", type=int, default=250)
    ap.add_argument(
        "--vault-root",
        default=str(DEFAULT_VAULT_ROOT),
        help="Path to Engineering Base root (overrides ENGINEERING_BASE_VAULT env var).",
    )
    args = ap.parse_args()

    pdf = Path(args.pdf)
    if not pdf.is_file():
        print(f"ERROR: PDF not found: {pdf}", file=sys.stderr)
        return 1
    pdf_slicer = Path(args.vault_root) / "00_system" / "det-tools" / "pdf_slicer.py"
    if not pdf_slicer.is_file():
        print(f"ERROR: pdf_slicer.py not found: {pdf_slicer}", file=sys.stderr)
        return 1
    entries = json.loads(Path(args.spec).read_text(encoding="utf-8"))
    if not isinstance(entries, list) or not entries:
        print("ERROR: spec must be a non-empty JSON list.", file=sys.stderr)
        return 1

    crops = run_crops(pdf, entries, Path(args.assets_dir), args.dpi, pdf_slicer)
    if not crops:
        return 1
    for s in build_sheets(crops, Path(args.sheet)):
        print(f"Contact sheet -> {s}")
    return 0 if len(crops) == len(entries) else 1


if __name__ == "__main__":
    sys.exit(main())
