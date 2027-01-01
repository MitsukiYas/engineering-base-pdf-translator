"""
Deterministic chunk checker and note finalizer for the Engineering Base vault.

Subcommands:
  check-chunk  Validate translated chunk Markdown files and asset links before merging.
  finalize     Merge chunks via pdf_slicer.py, apply template-compliant YAML frontmatter,
               rebuild 00_-08_ vault hubs via build_index.py, and run vault_check.py --strict.
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import sys
from datetime import date
from pathlib import Path
from typing import Any

from vault_paths import NO_VAULT_MSG, find_tool, resolve_vault_root

# Exact frontmatter key orders aligned with 00_system/templates/*.md
TEMPLATE_FIELDS: dict[str, list[str]] = {
    "theory": [
        "type",
        "domain",
        "title",
        "source_pdf",
        "source_revision",
        "source_pages",
        "partial_reason",
        "status",
        "last_verified",
        "tags",
    ],
    "electronic-component": [
        "type",
        "category",
        "mpn",
        "manufacturer",
        "package",
        "source_pdf",
        "source_revision",
        "source_pages",
        "partial_reason",
        "source_url",
        "status",
        "last_verified",
        "tags",
    ],
    "mechanical-part": [
        "type",
        "category",
        "mpn",
        "vendor_or_manufacturer",
        "standard",
        "material",
        "source_pdf",
        "source_revision",
        "source_pages",
        "partial_reason",
        "source_url",
        "status",
        "last_verified",
        "tags",
    ],
    "manual": [
        "type",
        "domain",
        "title",
        "vendor_or_project",
        "source_pdf",
        "source_revision",
        "source_pages",
        "partial_reason",
        "source_url",
        "status",
        "last_verified",
        "tags",
    ],
    "norm": [
        "type",
        "domain",
        "standard_code",
        "title",
        "source_pdf",
        "source_revision",
        "source_pages",
        "partial_reason",
        "status",
        "last_verified",
        "tags",
    ],
    "paper": [
        "type",
        "title",
        "authors",
        "venue",
        "year",
        "doi",
        "source_pdf",
        "source_revision",
        "source_pages",
        "partial_reason",
        "status",
        "last_verified",
        "tags",
    ],
}

DEFAULT_TAGS: dict[str, list[str]] = {
    "theory": ["theory"],
    "electronic-component": ["electrical", "component"],
    "mechanical-part": ["mechanical", "cots"],
    "manual": ["manual"],
    "norm": ["norm"],
    "paper": ["research", "paper"],
}

ALWAYS_QUOTED_FIELDS = {
    "domain",
    "category",
    "mpn",
    "manufacturer",
    "vendor_or_manufacturer",
    "vendor_or_project",
    "package",
    "standard",
    "standard_code",
    "material",
    "title",
    "authors",
    "venue",
    "year",
    "doi",
    "source_pdf",
    "source_revision",
    "source_pages",
    "source_url",
    "partial_reason",
    "last_verified",
}

PAGE_ANCHOR_RE = re.compile(r"<!--\s*Page\s+(\d+)\s*(?::[^>]*)?-->")
ASSET_LINK_RE = re.compile(r"!\[[^\]]*\]\((assets/[^)\s|#]+)")
TABLE_OPEN_RE = re.compile(r"<table\b", re.IGNORECASE)
TABLE_CLOSE_RE = re.compile(r"</table>", re.IGNORECASE)


def parse_page_ranges(spec: str) -> set[int]:
    """Parse '1-56' or '1-4,8,10-12' into a set of integer page numbers."""
    pages: set[int] = set()
    for part in spec.split(","):
        token = part.strip()
        if not token:
            continue
        if "-" in token:
            start_s, end_s = token.split("-", 1)
            start, end = int(start_s.strip()), int(end_s.strip())
            if end < start:
                raise ValueError(f"Invalid descending page range: {token}")
            pages.update(range(start, end + 1))
        else:
            pages.add(int(token))
    return pages


def yaml_quote(value: str) -> str:
    """Safely format a scalar string as double-quoted YAML without PyYAML."""
    escaped = value.replace("\\", "\\\\").replace('"', '\\"')
    return f'"{escaped}"'


def format_yaml_value(key: str, value: Any) -> str:
    """Serialize one YAML frontmatter key/value pair consistently with vault templates."""
    if isinstance(value, list):
        items = [str(v).strip() for v in value if str(v).strip()]
        return "[" + ", ".join(items) + "]"
    sval = "" if value is None else str(value)
    if key in ALWAYS_QUOTED_FIELDS:
        return yaml_quote(sval)
    if key in {"type", "status"} and re.fullmatch(r"[A-Za-z0-9_-]+", sval):
        return sval
    if sval == "" or any(ch in sval for ch in [":", "#", "&", '"', "'", "\n", "[", "]"]):
        return yaml_quote(sval)
    return sval


def build_frontmatter(note_type: str, metadata: dict[str, Any]) -> str:
    """Render unified YAML frontmatter in exact template field order."""
    ordered_keys = TEMPLATE_FIELDS[note_type]
    lines = ["---"]
    seen: set[str] = set()
    for key in ordered_keys:
        seen.add(key)
        if key in {"partial_reason", "source_pages"} and key not in metadata and note_type == "paper":
            continue
        if key == "partial_reason" and not metadata.get("partial_reason"):
            continue
        val = metadata.get(key, DEFAULT_TAGS[note_type] if key == "tags" else "")
        lines.append(f"{key}: {format_yaml_value(key, val)}")
    for key, val in metadata.items():
        if key not in seen:
            lines.append(f"{key}: {format_yaml_value(key, val)}")
    lines.append("---")
    return "\n".join(lines)


def collect_chunk_files(inputs: list[str]) -> list[Path]:
    """Resolve file/directory arguments into an ordered list of Markdown chunk files."""
    files: list[Path] = []
    for raw in inputs:
        p = Path(raw)
        if p.is_dir():
            chunk_matches = sorted(p.glob("chunk_*.md"))
            files.extend(chunk_matches if chunk_matches else sorted(p.glob("*.md")))
        elif p.is_file():
            files.append(p)
        else:
            raise FileNotFoundError(f"Chunk path not found: {p}")
    return files


def strip_inline_code(line: str) -> str:
    """Remove backtick-delimited inline code spans so math/delimiter checks avoid code examples."""
    return re.sub(r"`[^`]*`", "", line)


def inspect_chunk(path: Path, assets_dir: Path) -> tuple[list[str], set[int], list[str]]:
    """Inspect one translated chunk file for formatting, math, table, anchor, and asset errors."""
    errors: list[str] = []
    found_pages: set[int] = set()
    linked_assets: list[str] = []

    raw_text = path.read_text(encoding="utf-8-sig")
    lines = raw_text.splitlines()

    if lines and lines[0].strip() == "---":
        errors.append(f"{path.name}: line 1 starts with YAML frontmatter '---' (chunks must have no frontmatter)")

    in_code_fence = False
    in_display_math = False
    table_depth = 0
    math_open_line = 0
    table_open_line = 0

    for idx, line in enumerate(lines, start=1):
        stripped = line.strip()

        if stripped.startswith("```") or stripped.startswith("~~~"):
            in_code_fence = not in_code_fence
            continue
        if in_code_fence:
            continue

        # Check forbidden LaTeX delimiters outside code
        cleaned = strip_inline_code(line)
        if r"\(" in cleaned or r"\)" in cleaned or r"\[" in cleaned or r"\]" in cleaned:
            errors.append(f"{path.name}:{idx}: forbidden LaTeX delimiter '\\(' or '\\[' found (use $...$ / $$...$$)")

        # Track standalone $$ fences and single-line $$...$$
        if stripped == "$$":
            if not in_display_math:
                in_display_math = True
                math_open_line = idx
            else:
                in_display_math = False
            continue
        elif in_display_math and stripped == "":
            errors.append(f"{path.name}:{idx}: blank line inside $$...$$ block (opened at line {math_open_line})")

        # Track HTML <table> depth
        opens = len(TABLE_OPEN_RE.findall(cleaned))
        closes = len(TABLE_CLOSE_RE.findall(cleaned))
        if opens and table_depth == 0:
            table_open_line = idx
        table_depth += opens - closes
        if table_depth < 0:
            errors.append(f"{path.name}:{idx}: unmatched </table>")
            table_depth = 0
        elif table_depth > 0 and stripped == "" and opens == 0:
            errors.append(f"{path.name}:{idx}: blank line inside HTML <table> (opened at line {table_open_line})")

        # Check page anchors
        for m in PAGE_ANCHOR_RE.finditer(line):
            page_num = int(m.group(1))
            found_pages.add(page_num)
            if in_display_math:
                errors.append(f"{path.name}:{idx}: page anchor <!-- Page {page_num} --> inside $$...$$ block")
            if table_depth > 0:
                errors.append(f"{path.name}:{idx}: page anchor <!-- Page {page_num} --> inside HTML <table>")

        # Verify assets/<file> references
        for m in ASSET_LINK_RE.finditer(line):
            rel_asset = m.group(1)
            linked_assets.append(rel_asset)
            target = assets_dir / Path(rel_asset).name
            if not target.is_file():
                errors.append(f"{path.name}:{idx}: missing asset PNG '{target}'")

    if in_display_math:
        errors.append(f"{path.name}: unclosed $$ display math block opened at line {math_open_line}")
    if table_depth > 0:
        errors.append(f"{path.name}: unclosed <table> opened at line {table_open_line}")

    return errors, found_pages, linked_assets


def cmd_check_chunk(args: argparse.Namespace) -> int:
    """Execute the check-chunk subcommand."""
    assets_dir = Path(args.assets_dir)
    if not assets_dir.is_dir():
        print(f"ERROR: assets directory does not exist: {assets_dir}", file=sys.stderr)
        return 1

    try:
        chunk_files = collect_chunk_files(args.chunks)
    except FileNotFoundError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1

    if not chunk_files:
        print("ERROR: no chunk Markdown files found.", file=sys.stderr)
        return 1

    all_errors: list[str] = []
    all_pages: set[int] = set()
    total_links = 0

    for cf in chunk_files:
        errs, pages, links = inspect_chunk(cf, assets_dir)
        all_errors.extend(errs)
        all_pages.update(pages)
        total_links += len(links)

    missing_pages: list[int] = []
    if args.expect_pages:
        expected = parse_page_ranges(args.expect_pages)
        missing_pages = sorted(expected - all_pages)
        if missing_pages:
            all_errors.append(f"Missing page anchors: {missing_pages}")

    report = {
        "chunks_checked": len(chunk_files),
        "pages_found": sorted(all_pages),
        "missing_pages": missing_pages,
        "asset_links_checked": total_links,
        "error_count": len(all_errors),
        "errors": all_errors,
    }
    if args.report:
        report_path = Path(args.report)
        report_path.parent.mkdir(parents=True, exist_ok=True)
        report_path.write_text(json.dumps(report, indent=2), encoding="utf-8")

    print(
        f"Checked {len(chunk_files)} chunk(s), {len(all_pages)} page anchor(s), "
        f"{total_links} asset link(s) -> {len(all_errors)} error(s)."
    )
    for err in all_errors:
        print(f"  - {err}", file=sys.stderr)
    return 0 if not all_errors else 1


def append_audit_log(vault_root: Path, action: str, title: str, details: list[str]) -> Path:
    """Append a chronological entry to 00_system/log.md without mutating prior entries."""
    log_path = vault_root / "00_system" / "log.md"
    log_path.parent.mkdir(parents=True, exist_ok=True)
    if not log_path.exists():
        log_path.write_text(
            "# Engineering Base — Append-Only Audit Log\n\n"
            "> **Append-only trail:** Add new entries at the bottom only using `## [YYYY-MM-DD] <action> | <title>` "
            "(`init`, `ingest`, `verify`, `refactor`, `lint`, `decision`). Never edit or delete historical entries. "
            "Automated ingests append here via `finalize_note.py`.\n",
            encoding="utf-8", newline="\n",
        )
    existing = log_path.read_text(encoding="utf-8")
    stamp = date.today().isoformat()
    entry_lines = [f"## [{stamp}] {action} | {title}"]
    for item in details:
        clean = item.strip()
        if clean:
            entry_lines.append(clean if clean.startswith("- ") else f"- {clean}")
    entry_block = "\n".join(entry_lines) + "\n"
    sep = "" if existing.endswith("\n\n") else ("\n" if existing.endswith("\n") else "\n\n")
    log_path.write_text(existing + sep + entry_block, encoding="utf-8", newline="\n")
    return log_path


def cmd_log(args: argparse.Namespace) -> int:
    """Execute the standalone append-only audit log subcommand."""
    vault_root = resolve_vault_root(args.vault_root)
    if vault_root is None:
        print(NO_VAULT_MSG, file=sys.stderr)
        return 1
    if not vault_root.exists():
        print(f"ERROR: vault root not found: {vault_root}", file=sys.stderr)
        return 1
    log_path = append_audit_log(vault_root, args.action, args.title, args.details or [])
    print(f"Appended '{args.action}' log entry -> {log_path}")
    return 0


def run_step(cmd: list[str], cwd: Path) -> subprocess.CompletedProcess[str]:
    """Run a deterministic vault tool and surface clear output on error."""
    proc = subprocess.run(cmd, cwd=str(cwd), text=True, capture_output=True)
    if proc.stdout.strip():
        print(proc.stdout.strip())
    if proc.returncode != 0:
        if proc.stderr.strip():
            print(proc.stderr.strip(), file=sys.stderr)
        raise RuntimeError(f"Command failed (exit {proc.returncode}): {' '.join(cmd)}")
    return proc


def cmd_finalize(args: argparse.Namespace) -> int:
    """Execute the finalize subcommand."""
    vault_root = resolve_vault_root(args.vault_root)
    if vault_root is None:
        print(NO_VAULT_MSG, file=sys.stderr)
        return 1
    section_dir = Path(args.section_dir)
    output_md = Path(args.output)
    slicer = find_tool("pdf_slicer.py", vault_root)
    indexer = find_tool("build_index.py", vault_root)
    checker = find_tool("vault_check.py", vault_root)

    for required in [vault_root, section_dir, slicer]:
        if not required.exists():
            print(f"ERROR: required path not found: {required}", file=sys.stderr)
            return 1

    # Load optional JSON metadata first, then apply CLI flags cleanly
    metadata: dict[str, Any] = {}
    if args.meta_json:
        meta_path = Path(args.meta_json)
        if not meta_path.is_file():
            print(f"ERROR: --meta-json not found: {meta_path}", file=sys.stderr)
            return 1
        metadata.update(json.loads(meta_path.read_text(encoding="utf-8-sig")))

    cli_map = {
        "type": args.type,
        "domain": args.domain,
        "title": args.title,
        "source_pdf": args.source_pdf,
        "source_revision": args.source_revision,
        "source_pages": args.source_pages,
        "source_url": args.source_url,
        "status": args.status,
        "last_verified": args.last_verified,
        "partial_reason": args.partial_reason,
        "category": args.category,
        "mpn": args.mpn,
        "manufacturer": args.manufacturer,
        "vendor_or_manufacturer": args.vendor_or_manufacturer,
        "vendor_or_project": args.vendor_or_project,
        "package": args.package,
        "standard": args.standard,
        "standard_code": args.standard_code,
        "material": args.material,
        "authors": args.authors,
        "venue": args.venue,
        "year": args.year,
        "doi": args.doi,
    }
    for k, v in cli_map.items():
        if v is not None:
            metadata[k] = v

    if args.tags is not None:
        metadata["tags"] = [t.strip() for t in args.tags.split(",") if t.strip()]
    elif "tags" not in metadata:
        metadata["tags"] = list(DEFAULT_TAGS[args.type])

    for item in args.extra or []:
        if "=" not in item:
            print(f"ERROR: --extra requires key=value format, got '{item}'", file=sys.stderr)
            return 1
        k, v = item.split("=", 1)
        metadata[k.strip()] = v.strip()

    try:
        output_md.parent.mkdir(parents=True, exist_ok=True)
        run_step([sys.executable, str(slicer), "merge", str(section_dir), "-o", str(output_md)], vault_root)

        merged_text = output_md.read_text(encoding="utf-8")
        fm = build_frontmatter(args.type, metadata)
        updated_text, count = re.subn(r"^---\r?\n.*?\r?\n---", fm, merged_text, count=1, flags=re.DOTALL)
        if count == 0:
            updated_text = f"{fm}\n\n{merged_text}"
        output_md.write_text(updated_text, encoding="utf-8", newline="\n")
        print(f"Applied '{args.type}' YAML frontmatter -> {output_md}")

        if not args.skip_index:
            run_step([sys.executable, str(indexer), "--vault", str(vault_root)], vault_root)
        if not args.skip_check:
            # Require only this note's source PDF: other notes' PDFs may live on another machine.
            run_step(
                [
                    sys.executable, str(checker), "--vault", str(vault_root), "--strict",
                    "--raw-required-for", str(output_md.resolve()),
                ],
                vault_root,
            )

        if not args.skip_log:
            try:
                rel_note = output_md.resolve().relative_to(vault_root.resolve()).as_posix()
            except ValueError:
                rel_note = str(output_md)
            log_title = args.title or args.mpn or args.standard_code or output_md.stem
            details = [
                f"**Note:** `{rel_note}` (`type: {args.type}`, `status: {args.status}`, `source_pages: {metadata.get('source_pages', '')}`)",
                f"**Source:** `{args.source_pdf}`",
            ]
            if args.log_note:
                details.append(f"**Notes:** {args.log_note}")
            log_path = append_audit_log(vault_root, "ingest", log_title, details)
            print(f"Appended audit log entry -> {log_path}")

        qmd_updated = False
        qmd_embedded = False
        if not args.skip_qmd:
            qmd_fallback = Path.home() / ".bun" / "bin" / "qmd.exe"
            qmd_exe = shutil.which("qmd") or (str(qmd_fallback) if qmd_fallback.is_file() else None)
            if qmd_exe:
                proc = subprocess.run([qmd_exe, "update"], cwd=str(vault_root), text=True, capture_output=True)
                if proc.stdout.strip():
                    print(proc.stdout.strip())
                if proc.returncode != 0:
                    print(f"WARNING: 'qmd update' exited {proc.returncode}: {proc.stderr.strip()}", file=sys.stderr)
                else:
                    qmd_updated = True
                    if args.qmd_embed:
                        emb = subprocess.run(
                            [qmd_exe, "embed", "-c", args.qmd_collection, "--timeout", "0"],
                            cwd=str(vault_root),
                            text=True,
                            capture_output=True,
                        )
                        if emb.stdout.strip():
                            print(emb.stdout.strip())
                        if emb.returncode != 0:
                            print(f"WARNING: 'qmd embed' exited {emb.returncode}: {emb.stderr.strip()}", file=sys.stderr)
                        else:
                            qmd_embedded = True
                    else:
                        print(
                            f"NOTE: 'qmd update' refreshed BM25 keyword search only. "
                            f"Run 'qmd embed -c {args.qmd_collection} --timeout 0' (or pass --qmd-embed) "
                            f"so new/edited notes appear in vector search."
                        )

        if args.report:
            report_path = Path(args.report)
            report_path.parent.mkdir(parents=True, exist_ok=True)
            report_path.write_text(
                json.dumps(
                    {
                        "output": str(output_md),
                        "lines": len(updated_text.splitlines()),
                        "type": args.type,
                        "source_pages": metadata.get("source_pages", ""),
                        "index_rebuilt": not args.skip_index,
                        "vault_check_strict": not args.skip_check,
                        "qmd_updated": qmd_updated,
                        "qmd_embedded": qmd_embedded,
                    },
                    indent=2,
                ),
                encoding="utf-8",
            )
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1

    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Engineering Base PDF-to-Obsidian chunk validation and finalization helper."
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_chk = sub.add_parser("check-chunk", help="Validate translated chunk files and asset PNGs before merging.")
    p_chk.add_argument("--chunks", nargs="+", required=True, help="Chunk .md files or translated/ directory.")
    p_chk.add_argument("--assets-dir", required=True, help="Target assets/ directory for cropped PNGs.")
    p_chk.add_argument("--expect-pages", help="Expected page range, e.g. '1-56' or '1-4,8-12'.")
    p_chk.add_argument("--report", help="Optional path to write JSON validation report.")
    p_chk.set_defaults(func=cmd_check_chunk)

    p_fin = sub.add_parser(
        "finalize",
        help="Merge translated chunks, apply YAML frontmatter, rebuild 00_-08_ hubs, and run vault_check.py --strict.",
    )
    p_fin.add_argument("--vault-root", help="Path to Engineering Base root (default: see vault_paths.py).")
    p_fin.add_argument("--section-dir", required=True, help="Section dir under raw-work/ containing translated/.")
    p_fin.add_argument("--output", required=True, help="Target Markdown note path under 01_-08_.")
    p_fin.add_argument("--type", required=True, choices=sorted(TEMPLATE_FIELDS.keys()), help="Vault template type.")
    p_fin.add_argument("--source-pdf", required=True, help="Vault-relative path under raw/...")
    p_fin.add_argument("--source-pages", required=True, help="Translated page range, e.g. '1-56'.")
    p_fin.add_argument("--domain", help="Domain name (mechanical | electrical | control | embedded | cv-ml).")
    p_fin.add_argument("--title", help="Note title.")
    p_fin.add_argument("--source-revision", default="", help="Revision or edition string.")
    p_fin.add_argument("--source-url", help="Vendor or distributor URL (for electronic-component/mechanical-part/manual).")
    p_fin.add_argument("--status", default="ai-draft", choices=["ai-draft", "verified", "bench-tested"])
    p_fin.add_argument("--last-verified", default="", help="YYYY-MM-DD or empty string.")
    p_fin.add_argument("--tags", help="Comma-separated Obsidian tags.")
    p_fin.add_argument("--partial-reason", help="Explanation if only selected pages/chapters were translated.")
    p_fin.add_argument("--category", help="Component or mechanical part category.")
    p_fin.add_argument("--mpn", help="Manufacturer part number.")
    p_fin.add_argument("--manufacturer", help="Electronic component manufacturer.")
    p_fin.add_argument("--vendor-or-manufacturer", help="Mechanical part vendor or manufacturer.")
    p_fin.add_argument("--vendor-or-project", help="Manual vendor or project.")
    p_fin.add_argument("--package", help="IC package string.")
    p_fin.add_argument("--standard", help="Mechanical standard (e.g. NEMA 17, DIN 912).")
    p_fin.add_argument("--standard-code", help="Norm standard code (e.g. IPC-2221B).")
    p_fin.add_argument("--material", help="Mechanical part material.")
    p_fin.add_argument("--authors", help="Paper authors.")
    p_fin.add_argument("--venue", help="Paper venue/journal.")
    p_fin.add_argument("--year", help="Paper publication year.")
    p_fin.add_argument("--doi", help="Paper DOI.")
    p_fin.add_argument("--meta-json", help="Optional JSON file with frontmatter field overrides.")
    p_fin.add_argument("--extra", action="append", help="Extra key=value frontmatter field (repeatable).")
    p_fin.add_argument("--skip-index", action="store_true", help="Skip running build_index.py.")
    p_fin.add_argument("--skip-qmd", action="store_true", help="Skip running 'qmd update' after indexing.")
    p_fin.add_argument(
        "--qmd-embed",
        action="store_true",
        help="Also run 'qmd embed -c <collection> --timeout 0' after 'qmd update' to refresh vector search.",
    )
    p_fin.add_argument(
        "--qmd-collection",
        default="engineering-base",
        help="QMD collection name used with --qmd-embed (default: engineering-base).",
    )
    p_fin.add_argument("--skip-check", action="store_true", help="Skip running vault_check.py --strict.")
    p_fin.add_argument("--skip-log", action="store_true", help="Skip appending to 00_system/log.md.")
    p_fin.add_argument("--log-note", help="Optional note to include in the 00_system/log.md entry.")
    p_fin.add_argument("--report", help="Optional path to write JSON finalization summary.")
    p_fin.set_defaults(func=cmd_finalize)

    p_log = sub.add_parser("log", help="Append an entry to 00_system/log.md without modifying history.")
    p_log.add_argument("--vault-root", help="Path to Engineering Base root (default: see vault_paths.py).")
    p_log.add_argument(
        "--action",
        required=True,
        choices=["init", "ingest", "verify", "refactor", "lint", "decision"],
        help="Log entry action verb.",
    )
    p_log.add_argument("--title", required=True, help="Short entry title.")
    p_log.add_argument("--details", action="append", help="Bullet detail line (repeatable).")
    p_log.set_defaults(func=cmd_log)

    return parser


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
