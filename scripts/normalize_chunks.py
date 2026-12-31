#!/usr/bin/env python3
"""Normalize translated chunks before merging (deterministic, idempotent).

Fixes, outside fenced code blocks and HTML comments only:
  1. Heading levels of numbered sections: 1 -> ##, 1.1 -> ###, 1.1.1 -> ####, ...
     (max ######). Unnumbered headings are never touched; review those by eye.
  2. One-line display math: $$x$$ on its own line -> $$ / x / $$ on three lines.
  3. Dead in-document links: [Table 8-1](#tbl-8-1) -> Table 8-1.

Usage:
    python normalize_chunks.py <translated_dir> [--check] [--base-level 2] [--skip-headings]

--check        Report what would change without writing (exit code 1 if anything would).
--base-level   Markdown level for a one-number section ("1 Features"). Default 2.
--skip-headings  For books whose headings do not follow section numbering.
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

# "3.1 Title", "3.3.4. Title", or a one-number section followed by a real word
# ("1 Features", "## 2. Absolute..."), but not "2 x 2 package" or "5 V supply".
UNIT = r"(?![ \t]+(?:[munkMGµμ]?(?:V|A|W|F|H|Hz|m|s|Ω)|°C|x|×|%)(?![A-Za-z]))"
MULTI = re.compile(r"^(#{1,6})[ \t]+(\d{1,2}(?:\.\d{1,2})+)(\.?)(?=[ \t])" + UNIT)
SINGLE = re.compile(r"^(#{1,6})[ \t]+(\d{1,2})(\.?)(?=[ \t]+[A-Z][A-Za-z]{2,})")
ONE_LINE_MATH = re.compile(r"^\$\$(?!\$)(.+?)\$\$[ \t]*$")
DEAD_LINK = re.compile(r"(?<!!)\[([^\]\n]+)\]\(#[^)\s]+\)")
FENCE = re.compile(r"^[ \t]*(```|~~~)")


def normalize(text: str, base: int, headings: bool) -> tuple[str, list[str]]:
    out: list[str] = []
    notes: list[str] = []
    fence = ""
    for n, line in enumerate(text.split("\n"), 1):
        m = FENCE.match(line)
        if m:
            fence = "" if fence == m.group(1) else (fence or m.group(1))
            out.append(line)
            continue
        if fence or line.startswith("<!--"):
            out.append(line)
            continue
        if headings:
            h = MULTI.match(line) or SINGLE.match(line)
            if h:
                want = "#" * min(6, base + h.group(2).count("."))
                if h.group(1) != want:
                    notes.append(f"{n}: heading {h.group(1)} -> {want}  {line.lstrip('# ')[:60]}")
                    line = want + line[len(h.group(1)):]
        linked = DEAD_LINK.sub(r"\1", line)
        if linked != line:
            notes.append(f"{n}: in-document link -> plain text")
            line = linked
        eq = ONE_LINE_MATH.match(line)
        if eq and "$$" not in eq.group(1):
            notes.append(f"{n}: one-line $$...$$ split")
            out += ["$$", eq.group(1).strip(), "$$"]
            continue
        out.append(line)
    return "\n".join(out), notes


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("translated_dir")
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--base-level", type=int, default=2, choices=range(1, 5))
    ap.add_argument("--skip-headings", action="store_true")
    args = ap.parse_args()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")

    files = sorted(Path(args.translated_dir).glob("chunk_*.md"))
    if not files:
        print(f"ERROR: no chunk_*.md files in {args.translated_dir}", file=sys.stderr)
        return 2
    total = 0
    for f in files:
        text = f.read_text(encoding="utf-8")
        new, notes = normalize(text, args.base_level, not args.skip_headings)
        for note in notes:
            print(f"{f.name}:{note}")
        total += len(notes)
        if notes and not args.check:
            f.write_text(new, encoding="utf-8", newline="\n")
    print(f"{len(files)} chunk(s), {total} {'change(s) needed' if args.check else 'fix(es) applied'}.")
    return 1 if args.check and total else 0


if __name__ == "__main__":
    sys.exit(main())
