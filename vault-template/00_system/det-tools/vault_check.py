#!/usr/bin/env python3
r"""
Deterministic Zero-Token Integrity Auditor for Engineering Base Vault.

Stdlib-only (no external dependencies). Checks:
  1. Hub hierarchy & orphan notes:
     - Root `00_engineering-base.md` links to every domain hub `0X_<domain>.md`.
     - Every populated nested category/book hub (`hub_index_name`) is linked from its domain hub.
     - Every `.md` note under `01_`..`08_` is linked from its folder's hub (`0X_<domain>.md` or `0X_<category>.md`).
     - Flags any leftover legacy `index.md` files under root or `01_`..`08_`.
  2. Broken image embeds: Every ![...](path) or ![[file]] resolves to an existing file on disk.
  3. Broken source_pdf references: Every non-empty `source_pdf:` in YAML frontmatter exists in raw/.
  4. Verification status counts: `ai-draft`, `verified`, `bench-tested`, or missing status.
  5. Unresolved review markers: `<!-- TODO_CROP:`, `[ILLEGIBLE`, `[UNVERIFIED`.
  6. Obsidian syntax hazards: `\(...\)` / `\[...\]` outside code blocks, or blank lines inside `<table>`.
  7. 100% page coverage: Every page listed in `source_pages:` has a matching `<!-- Page N` anchor,
     and (when PyMuPDF is installed) warns if a note covers fewer pages than its `source_pdf`
     without an explicit `partial_reason:` field in frontmatter.

Usage:
  python 00_system/det-tools/vault_check.py
  python 00_system/det-tools/vault_check.py --vault "C:\path\to\vault"
  python 00_system/det-tools/vault_check.py --strict   # exit 1 on errors OR unresolved markers
"""

from __future__ import annotations

import argparse
import re
import sys
from collections import Counter
from pathlib import Path
from urllib.parse import unquote

DOMAIN_PREFIXES = ("01_", "02_", "03_", "04_", "05_", "06_", "07_", "08_")
ROOT_INDEX_NAME = "00_engineering-base.md"

RE_MD_LINK = re.compile(r"(!?)\[([^\]]*)\]\(([^)]+)\)")
RE_WIKILINK_EMBED = re.compile(r"!\[\[([^\]|#]+)(?:[#|][^\]]*)?\]\]")
RE_BAD_LATEX = re.compile(r"(\\\(|\\\)|\\\[|\\\])")
RE_MARKER = re.compile(r"(<!--\s*TODO_CROP:|\[ILLEGIBLE|\[UNVERIFIED)", re.IGNORECASE)
RE_PAGE_ANCHOR = re.compile(r"<!--\s*Page\s+(\d+)\b", re.IGNORECASE)

try:
    import pymupdf as fitz  # Optional: enables full-PDF page-count coverage check
except ImportError:
    try:
        import fitz  # type: ignore[no-redef]
    except ImportError:
        fitz = None


def hub_index_name(dom: Path, folder: Path) -> str:
    """Return the hierarchical hub filename for `folder` inside `dom`."""
    if folder.resolve() == dom.resolve():
        return f"{dom.name}.md"
    num = dom.name.split("_", 1)[0]
    parts = list(folder.relative_to(dom).parts)
    if len(parts) >= 2 and parts[0] in ("components", "ecosystems"):
        parts = parts[1:]
    return f"{num}_{'_'.join(parts)}.md"


def parse_source_pages(spec: str) -> set[int]:
    """Parse frontmatter `source_pages` like '1-15' or '1-4,8,10-12' into a set of ints."""
    pages: set[int] = set()
    for part in spec.split(","):
        part = part.strip()
        if not part:
            continue
        if "-" in part:
            a, b = part.split("-", 1)
            if a.strip().isdigit() and b.strip().isdigit():
                start, end = int(a.strip()), int(b.strip())
                if 1 <= start <= end:
                    pages.update(range(start, end + 1))
        elif part.isdigit():
            pages.add(int(part))
    return pages


def parse_frontmatter(text: str) -> dict[str, str]:
    """Minimal stdlib YAML frontmatter key:value parser."""
    if not text.startswith("---"):
        return {}
    lines = text.splitlines()
    if len(lines) < 3 or lines[0].strip() != "---":
        return {}
    data: dict[str, str] = {}
    for line in lines[1:]:
        if line.strip() == "---":
            break
        if ":" in line and not line.startswith((" ", "\t", "-")):
            key, val = line.split(":", 1)
            cleaned = val.split("#", 1)[0].strip().strip('"').strip("'")
            data[key.strip()] = cleaned
    return data


def strip_fenced_code_blocks(text: str) -> list[tuple[int, str]]:
    """Return (1-based line_no, line) excluding fenced code blocks."""
    out: list[tuple[int, str]] = []
    in_fence = False
    for idx, line in enumerate(text.splitlines(), start=1):
        stripped = line.lstrip()
        if stripped.startswith("```") or stripped.startswith("~~~"):
            in_fence = not in_fence
            continue
        if not in_fence:
            out.append((idx, line))
    return out


def extract_linked_paths(md_path: Path, text: str) -> set[Path]:
    """Extract resolved local file paths linked via standard Markdown links from md_path."""
    linked: set[Path] = set()
    for _, line in strip_fenced_code_blocks(text):
        for m in RE_MD_LINK.finditer(line):
            raw_target = m.group(3).strip()
            if raw_target.startswith(("http://", "https://", "mailto:", "#", "file://")):
                continue
            target_no_anchor = unquote(raw_target.split("#", 1)[0].strip().strip("<>"))
            if not target_no_anchor:
                continue
            resolved = (md_path.parent / target_no_anchor).resolve()
            linked.add(resolved)
    return linked


def check_html_table_blank_lines(lines: list[tuple[int, str]]) -> list[int]:
    """Detect blank lines inside <table>...</table> blocks (breaks Obsidian HTML rendering)."""
    bad_lines: list[int] = []
    in_table = False
    for line_no, line in lines:
        low = line.lower()
        if "<table" in low:
            in_table = True
        if in_table and line.strip() == "":
            bad_lines.append(line_no)
        if "</table>" in low:
            in_table = False
    return bad_lines


def main(argv: list[str] | None = None) -> int:
    default_vault = Path(__file__).resolve().parents[2]
    parser = argparse.ArgumentParser(description="Deterministic integrity audit for Engineering Base vault.")
    parser.add_argument("--vault", default=str(default_vault), help="Path to vault root.")
    parser.add_argument(
        "--strict",
        action="store_true",
        help="Return non-zero exit code if warnings or unresolved markers exist too.",
    )
    parser.add_argument(
        "--require-raw",
        action="store_true",
        help="Warn on missing raw/ source_pdf files even when the vault's raw/ directory is absent on this machine.",
    )
    parser.add_argument(
        "--raw-required-for",
        action="append",
        default=[],
        metavar="NOTE",
        help=(
            "Require the raw/ source_pdf only for this note (repeatable; absolute or vault-relative path). "
            "Missing raw/ PDFs of all other notes are summarized in one line instead of warned about. "
            "Used by finalize_note.py so machines with a partial raw/ can ingest new notes."
        ),
    )
    args = parser.parse_args(argv)

    vault = Path(args.vault).resolve()
    if not vault.exists():
        print(f"Error: Vault path not found: {vault}", file=sys.stderr)
        return 1

    if args.require_raw and args.raw_required_for:
        parser.error("--require-raw and --raw-required-for are mutually exclusive.")
    raw_required_for = {(vault / p).resolve() for p in args.raw_required_for}
    for p in sorted(raw_required_for):
        if not p.is_file():
            print(f"Error: --raw-required-for note not found: {p}", file=sys.stderr)
            return 1

    raw_dir_present = (vault / "raw").is_dir()
    skipped_missing_raw_count = 0

    errors: list[str] = []
    warnings: list[str] = []
    markers: list[str] = []
    status_counts: Counter[str] = Counter()
    linked_notes_count = 0

    if (vault / "index.md").exists():
        warnings.append("Legacy root index.md found; run build_index.py")

    # Check root hub (00_engineering-base.md)
    root_index = vault / ROOT_INDEX_NAME
    if not root_index.exists():
        errors.append(f"Missing root hub: {ROOT_INDEX_NAME}")
    else:
        root_links = extract_linked_paths(root_index, root_index.read_text(encoding="utf-8"))
        for d in sorted(vault.iterdir()):
            if d.is_dir() and d.name.startswith(DOMAIN_PREFIXES):
                dom_hub_name = hub_index_name(d, d)
                dom_idx = (d / dom_hub_name).resolve()
                if not dom_idx.exists():
                    errors.append(f"Missing domain hub: {d.name}/{dom_hub_name}")
                elif dom_idx not in root_links:
                    errors.append(f"Domain hub not linked in {ROOT_INDEX_NAME}: {d.name}/{dom_hub_name}")

    domain_dirs = sorted(
        d for d in vault.iterdir() if d.is_dir() and d.name.startswith(DOMAIN_PREFIXES)
    )

    all_notes: list[Path] = []
    for dom in domain_dirs:
        for legacy in sorted(dom.rglob("index.md")):
            warnings.append(
                f"Legacy index.md found; run build_index.py: {legacy.relative_to(vault).as_posix()}"
            )

        dom_hub = dom / hub_index_name(dom, dom)
        dom_links: set[Path] = set()
        if dom_hub.exists():
            dom_links = extract_linked_paths(dom_hub, dom_hub.read_text(encoding="utf-8", errors="replace"))

        checked_sub_hubs: set[Path] = set()

        for md in sorted(dom.rglob("*.md")):
            if "assets" in md.relative_to(dom).parts:
                continue
            if md.name == "index.md":
                continue
            if md.name == hub_index_name(dom, md.parent):
                continue

            all_notes.append(md)
            rel = md.relative_to(vault).as_posix()

            # 1. Orphan & hub-connectivity check
            expected_hub_name = hub_index_name(dom, md.parent)
            folder_hub = md.parent / expected_hub_name
            if not folder_hub.exists():
                warnings.append(
                    f"Missing leaf hub `{folder_hub.relative_to(vault).as_posix()}` (run build_index.py)"
                )
            else:
                if folder_hub.resolve() != dom_hub.resolve() and folder_hub.resolve() not in checked_sub_hubs:
                    checked_sub_hubs.add(folder_hub.resolve())
                    if dom_hub.exists() and folder_hub.resolve() not in dom_links:
                        warnings.append(
                            f"Nested hub not linked in {dom.name}/{dom_hub.name}: {folder_hub.relative_to(vault).as_posix()}"
                        )
                if md.resolve() not in extract_linked_paths(
                    folder_hub, folder_hub.read_text(encoding="utf-8", errors="replace")
                ):
                    warnings.append(f"Orphan note (not in {folder_hub.relative_to(vault).as_posix()}): {rel}")

            text = md.read_text(encoding="utf-8", errors="replace")
            fm = parse_frontmatter(text)

            # 2. Status tracking
            st = fm.get("status", "").strip()
            status_counts[st if st else "(missing status)"] += 1
            if not st:
                warnings.append(f"Missing `status:` in YAML frontmatter: {rel}")

            # 3. source_pdf existence & 100% page coverage check
            src_pdf = fm.get("source_pdf", "").strip()
            src_path: Path | None = None
            if src_pdf and src_pdf.lower() not in ("none", "n/a", "null", ""):
                src_path = (vault / src_pdf).resolve()
                if not src_path.exists():
                    is_raw_ref = src_pdf.replace("\\", "/").startswith("raw/")
                    if raw_required_for:
                        raw_required = md.resolve() in raw_required_for
                    else:
                        raw_required = raw_dir_present or args.require_raw
                    if is_raw_ref and not raw_required:
                        skipped_missing_raw_count += 1
                    else:
                        warnings.append(f"Missing source_pdf `{src_pdf}` referenced by: {rel}")

            src_pages_spec = fm.get("source_pages", "").strip()
            expected_pages = parse_source_pages(src_pages_spec) if src_pages_spec else set()
            anchored_pages = {int(m.group(1)) for m in RE_PAGE_ANCHOR.finditer(text)}
            if expected_pages:
                missing_anchors = sorted(expected_pages - anchored_pages)
                if missing_anchors:
                    errors.append(
                        f"Incomplete page anchors in {rel}: source_pages='{src_pages_spec}' missing <!-- Page N --> for {missing_anchors}"
                    )

            partial_reason = fm.get("partial_reason", "").strip()
            if (
                fitz is not None
                and src_path is not None
                and src_path.exists()
                and src_path.suffix.lower() == ".pdf"
                and expected_pages
                and not partial_reason
            ):
                try:
                    with fitz.open(src_path) as pdf_doc:
                        total_pdf_pages = pdf_doc.page_count
                    if len(expected_pages) < total_pdf_pages:
                        warnings.append(
                            f"Partial PDF coverage in {rel}: covers {len(expected_pages)}/{total_pdf_pages} pages of `{src_pdf}` without `partial_reason:`"
                        )
                except Exception:
                    pass

            # Strip code blocks for content checks
            lines = strip_fenced_code_blocks(text)

            # 4. Broken image embeds & relative Markdown links
            outgoing_md_links: set[Path] = set()
            for line_no, line in lines:
                for m in RE_MD_LINK.finditer(line):
                    is_img, _, raw_target = m.group(1) == "!", m.group(2), m.group(3).strip()
                    if raw_target.startswith(("http://", "https://", "mailto:", "#", "file://")):
                        continue
                    target_clean = unquote(raw_target.split("#", 1)[0].strip().strip("<>"))
                    if not target_clean:
                        continue
                    resolved = (md.parent / target_clean).resolve()
                    if not resolved.exists():
                        kind = "Broken image embed" if is_img else "Broken relative link"
                        errors.append(f"{kind} `{raw_target}` at {rel}:{line_no}")
                    elif not is_img and resolved.suffix.lower() == ".md" and resolved != md.resolve():
                        outgoing_md_links.add(resolved)

                for wm in RE_WIKILINK_EMBED.finditer(line):
                    warnings.append(
                        f"Wikilink embed `![[{wm.group(1)}]]` (prefer standard Markdown relative link) at {rel}:{line_no}"
                    )

                # 5. Unresolved markers
                if RE_MARKER.search(line):
                    markers.append(f"{rel}:{line_no} -> {line.strip()[:100]}")

                # 6. Non-Obsidian LaTeX delimiters (ignore inline code spans)
                cleaned_line = re.sub(r"`[^`]*`", "", line)
                if RE_BAD_LATEX.search(cleaned_line):
                    warnings.append(
                        f"Non-Obsidian LaTeX delimiter (use $ / $$) at {rel}:{line_no}"
                    )

            if outgoing_md_links:
                linked_notes_count += 1

            # 7. Blank lines inside raw HTML tables
            for bad_ln in check_html_table_blank_lines(lines):
                errors.append(f"Blank line inside HTML <table> at {rel}:{bad_ln}")

    # Report
    print(f"=== Engineering Base Vault Audit ({vault}) ===")
    print(f"Domain notes scanned: {len(all_notes)}")
    if status_counts:
        summary = ", ".join(f"{k}: {v}" for k, v in sorted(status_counts.items()))
        print(f"Status breakdown:     {summary}")
    else:
        print("Status breakdown:     (no notes yet)")
    unlinked_count = len(all_notes) - linked_notes_count
    print(f"Cross-link coverage:  {linked_notes_count} / {len(all_notes)} notes with outgoing .md links ({unlinked_count} unlinked)")
    if skipped_missing_raw_count and raw_required_for:
        print(
            f"Raw PDF check:        required only for {len(raw_required_for)} selected note(s); "
            f"{skipped_missing_raw_count} other note(s) reference raw/ PDFs not on this machine"
        )
    elif skipped_missing_raw_count:
        print(
            f"Raw PDF check:        skipped (raw/ absent on this machine; {skipped_missing_raw_count} note(s) reference raw/; pass --require-raw to warn)"
        )
    print()

    if errors:
        print(f"ERRORS ({len(errors)}):")
        for e in errors:
            print(f"  [ERROR] {e}")
        print()

    if warnings:
        print(f"WARNINGS ({len(warnings)}):")
        for w in warnings:
            print(f"  [WARN]  {w}")
        print()

    if markers:
        print(f"UNRESOLVED MARKERS ({len(markers)}):")
        for mk in markers:
            print(f"  [TODO]  {mk}")
        print()

    if not errors and not warnings and not markers:
        print("OK — Zero errors, zero warnings, zero unresolved markers.")
        return 0

    if errors:
        return 1
    if args.strict and (warnings or markers):
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
