#!/usr/bin/env python3
r"""
Deterministic 3-Level Hub Index Builder for Engineering Base Vault.

Stdlib-only, zero LLM tokens, <0.1s runtime.
Maintains a clean, non-bloated 3-level hierarchy with unique, graph-friendly names:
  - Level 1 (`00_engineering-base.md`): Links only to the 8 domain hubs (with live note counts).
  - Level 2 (`01_mechanical/01_mechanical.md` .. `08_system-integration/08_system-integration.md`):
    Compact table of populated category/book hubs (with live note counts & status summary),
    plus direct notes if any live at the domain root (e.g. `07_lessons-learned/`).
  - Level 3 (each populated subfolder's `<domain_num>_<category>.md`, e.g. `02_mosfets-and-drivers.md`):
    Compact Markdown table of the `.md` notes in that folder, parsed from YAML frontmatter.

Only replaces content between `<!-- AUTO-INDEX:START -->` and `<!-- AUTO-INDEX:END -->`,
preserving any handwritten overview notes or headers placed above/below those markers.

Usage:
  python 00_system/det-tools/build_index.py
  python 00_system/det-tools/build_index.py --vault "C:\path\to\vault"
"""

from __future__ import annotations

import argparse
import re
import sys
from collections import Counter
from pathlib import Path

DOMAIN_PREFIXES = ("01_", "02_", "03_", "04_", "05_", "06_", "07_", "08_")
ROOT_INDEX_NAME = "00_engineering-base.md"
START_MARKER = "<!-- AUTO-INDEX:START -->"
END_MARKER = "<!-- AUTO-INDEX:END -->"

DOMAIN_DESCRIPTIONS = {
    "01_mechanical": "Mechanical theory, handbooks, ISO/DIN/ASME norms, COTS parts, couplings/interfaces, materials & DFM",
    "02_electrical-and-pcb": "Electrical theory, manuals, IPC/IEC norms, datasheet dossiers, PCB design rules, verified subcircuits",
    "03_control-and-dynamics": "Control theory, manuals, safety/margin norms, plant modeling, tuning & architectures",
    "04_embedded-and-interfaces": "Embedded theory, SDK manuals, MISRA/bus norms, STM32/ESP32/Arduino/RPi ecosystems, protocols, quick UIs",
    "05_cv-and-ml": "CV/ML theory, framework manuals, evaluation/calibration norms, cameras/optics, verified pipelines",
    "06_research-and-literature": "Academic papers, sourced market/component trade studies, academic writing checklists",
    "07_lessons-learned": "Hardware bench post-mortems, failure root causes, verified fixes",
    "08_system-integration": "Electromechanical sizing, power/thermal budgets, enclosure clearances, chassis/PCB EMC & grounding",
}


def hub_index_name(dom: Path, folder: Path) -> str:
    """Return the hierarchical hub filename for `folder` inside `dom`."""
    if folder.resolve() == dom.resolve():
        return f"{dom.name}.md"
    num = dom.name.split("_", 1)[0]
    parts = list(folder.relative_to(dom).parts)
    if len(parts) >= 2 and parts[0] in ("components", "ecosystems"):
        parts = parts[1:]
    return f"{num}_{'_'.join(parts)}.md"


def is_hub_index(dom: Path, md: Path) -> bool:
    """Return True if `md` is a hierarchical hub note (or legacy index.md)."""
    return md.name == hub_index_name(dom, md.parent) or md.name == "index.md"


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


def first_h1(text: str) -> str:
    """Fallback title from first `# Heading` if frontmatter lacks title/mpn."""
    for line in text.splitlines():
        if line.startswith("# "):
            return line[2:].strip()
    return ""


def md_escape(val: str) -> str:
    return val.replace("|", "\\|").strip()


def upsert_auto_block(file_path: Path, default_header: str, auto_body: str) -> bool:
    """Replace only the AUTO-INDEX block if markers exist; otherwise write default_header + block."""
    block = f"{START_MARKER}\n{auto_body.rstrip()}\n{END_MARKER}"

    if file_path.exists():
        existing = file_path.read_text(encoding="utf-8")
        if START_MARKER in existing and END_MARKER in existing:
            pattern = re.compile(
                re.escape(START_MARKER) + r".*?" + re.escape(END_MARKER),
                re.DOTALL,
            )
            new_text = pattern.sub(lambda _: block, existing, count=1)
        else:
            preamble_lines: list[str] = []
            for line in existing.splitlines():
                if line.startswith("## "):
                    break
                preamble_lines.append(line)
            preamble = "\n".join(preamble_lines).rstrip()
            if not preamble:
                preamble = default_header.rstrip()
            new_text = f"{preamble}\n\n{block}\n"
    else:
        new_text = f"{default_header.rstrip()}\n\n{block}\n"

    if file_path.exists() and file_path.read_text(encoding="utf-8") == new_text:
        return False
    file_path.write_text(new_text, encoding="utf-8")
    return True


def format_status_counts(counter: Counter[str]) -> str:
    if not counter:
        return "—"
    order = ("bench-tested", "verified", "ai-draft")
    parts: list[str] = []
    for k in order:
        if counter.get(k):
            parts.append(f"{counter[k]} `{k}`")
    for k, v in sorted(counter.items()):
        if k not in order and v:
            parts.append(f"{v} `{k}`")
    return ", ".join(parts)


def build_notes_table(notes: list[Path]) -> tuple[str, Counter[str]]:
    """Build a compact Markdown table for notes directly inside a folder."""
    counts: Counter[str] = Counter()
    rows: list[str] = [
        "| Note | Identifier / Title | Vendor / Source | Package / Pages | Status |",
        "| :--- | :--- | :--- | :--- | :---: |",
    ]
    for md in sorted(notes, key=lambda p: p.name.lower()):
        txt = md.read_text(encoding="utf-8", errors="replace")
        fm = parse_frontmatter(txt)
        status = fm.get("status", "").strip() or "missing"
        counts[status] += 1

        ident = (
            fm.get("mpn")
            or fm.get("standard_code")
            or fm.get("title")
            or first_h1(txt)
            or md.stem
        )
        vendor = (
            fm.get("manufacturer")
            or fm.get("vendor_or_manufacturer")
            or fm.get("vendor_or_project")
            or fm.get("authors")
            or fm.get("domain")
            or "—"
        )
        pkg = fm.get("package") or fm.get("standard") or fm.get("venue") or ""
        pages = fm.get("source_pages") or ""
        if pkg and pages:
            details = f"{pkg} (p. {pages})"
        elif pages:
            details = f"p. {pages}"
        elif pkg:
            details = pkg
        else:
            details = "—"

        rows.append(
            f"| [{md.name}]({md.name}) | {md_escape(ident)} | {md_escape(vendor)} | {md_escape(details)} | `{status}` |"
        )
    return "\n".join(rows), counts


def domain_title(dom_name: str) -> str:
    num, rest = dom_name.split("_", 1)
    pretty = (
        rest.replace("-", " ")
        .title()
        .replace("Pcb", "PCB")
        .replace("Cv And Ml", "Computer Vision & Machine Learning")
    )
    return f"# {num} — {pretty} Hub"


def main(argv: list[str] | None = None) -> int:
    default_vault = Path(__file__).resolve().parents[2]
    parser = argparse.ArgumentParser(description="Deterministically build 3-level 00_-08_ hub files.")
    parser.add_argument("--vault", default=str(default_vault), help="Path to vault root.")
    args = parser.parse_args(argv)

    vault = Path(args.vault).resolve()
    if not vault.exists():
        print(f"Error: Vault path not found: {vault}", file=sys.stderr)
        return 1

    domain_dirs = sorted(
        d for d in vault.iterdir() if d.is_dir() and d.name.startswith(DOMAIN_PREFIXES)
    )

    updated_files = 0
    created_sub_hubs = 0
    removed_legacy = 0
    domain_summaries: list[tuple[str, int, Counter[str]]] = []

    # Remove legacy root index.md if present
    legacy_root = vault / "index.md"
    if legacy_root.exists():
        legacy_root.unlink()
        removed_legacy += 1

    for dom in domain_dirs:
        # Remove legacy index.md files inside domain
        for old_idx in list(dom.rglob("index.md")):
            old_idx.unlink()
            removed_legacy += 1

        # Find all .md notes in this domain (excluding hubs and anything under assets/)
        direct_notes: list[Path] = []
        folders_with_notes: dict[Path, list[Path]] = {}

        for md in sorted(dom.rglob("*.md")):
            if "assets" in md.relative_to(dom).parts:
                continue
            if is_hub_index(dom, md):
                continue
            if md.parent == dom:
                direct_notes.append(md)
            else:
                folders_with_notes.setdefault(md.parent, []).append(md)

        dom_total = len(direct_notes)
        dom_counts: Counter[str] = Counter()

        # Remove stale auto-generated leaf hub files whose folders no longer contain notes
        for existing_md in sorted(dom.rglob("*.md")):
            if "assets" in existing_md.relative_to(dom).parts:
                continue
            if existing_md.parent == dom:
                continue
            if existing_md.name == hub_index_name(dom, existing_md.parent) and existing_md.parent not in folders_with_notes:
                txt = existing_md.read_text(encoding="utf-8", errors="replace")
                if START_MARKER in txt and END_MARKER in txt:
                    existing_md.unlink()

        # Build Level-3 leaf hub for every populated subfolder
        sub_rows: list[str] = [
            "| Category / Subfolder | Hub | Notes | Status |",
            "| :--- | :--- | :---: | :--- |",
        ]
        for folder in sorted(folders_with_notes.keys(), key=lambda p: p.relative_to(dom).as_posix().lower()):
            notes = folders_with_notes[folder]
            rel_folder = folder.relative_to(dom).as_posix()
            leaf_name = hub_index_name(dom, folder)
            table_md, f_counts = build_notes_table(notes)
            dom_total += len(notes)
            dom_counts.update(f_counts)

            depth = len(folder.relative_to(dom).parts)
            dom_hub_name = hub_index_name(dom, dom)
            up_to_dom = "../" * depth + dom_hub_name
            header = (
                f"# `{dom.name}/{rel_folder}/`\n\n"
                f"> **Domain Hub:** [`{dom_hub_name}`]({up_to_dom}) | **Notes:** {len(notes)}"
            )
            sub_hub_path = folder / leaf_name
            existed = sub_hub_path.exists()
            changed = upsert_auto_block(sub_hub_path, header, table_md)
            if changed:
                updated_files += 1
                if not existed:
                    created_sub_hubs += 1

            sub_rows.append(
                f"| `{rel_folder}/` | [{leaf_name}]({rel_folder}/{leaf_name}) | {len(notes)} | {format_status_counts(f_counts)} |"
            )

        # Build Level-2 domain hub (`0X_<domain>.md`)
        dom_sections: list[str] = []
        if folders_with_notes:
            dom_sections.append("## Populated Categories\n\n" + "\n".join(sub_rows))
        if direct_notes:
            direct_table, d_counts = build_notes_table(direct_notes)
            dom_counts.update(d_counts)
            dom_sections.append("## Direct Notes\n\n" + direct_table)

        empty_top_dirs = sorted(
            d.name
            for d in dom.iterdir()
            if d.is_dir()
            and d.name != "assets"
            and not any(f == d or d in f.parents for f in folders_with_notes)
        )
        if empty_top_dirs:
            empty_str = ", ".join(f"`{name}/`" for name in empty_top_dirs)
            dom_sections.append(f"## Empty Folders\n\n{empty_str}")

        if not dom_sections:
            dom_sections.append("*(No notes yet.)*")

        dom_default_header = (
            f"{domain_title(dom.name)}\n\n"
            f"> **Root Hub:** [`{ROOT_INDEX_NAME}`](../{ROOT_INDEX_NAME}) | **Raw PDFs:** `raw/{dom.name}/`"
        )
        dom_hub_path = dom / hub_index_name(dom, dom)
        if upsert_auto_block(dom_hub_path, dom_default_header, "\n\n".join(dom_sections)):
            updated_files += 1

        domain_summaries.append((dom.name, dom_total, dom_counts))

    # Build Level-1 root hub (`00_engineering-base.md`)
    root_rows: list[str] = [
        "## Domains",
        "",
        "| Domain Hub | Scope | Notes | Status |",
        "| :--- | :--- | :---: | :--- |",
    ]
    grand_total = 0
    for dom_name, count, counts in domain_summaries:
        grand_total += count
        desc = DOMAIN_DESCRIPTIONS.get(dom_name, "")
        dom_hub_rel = f"{dom_name}/{dom_name}.md"
        root_rows.append(
            f"| [`{dom_name}.md`]({dom_hub_rel}) | {desc} | {count} | {format_status_counts(counts)} |"
        )
    root_rows.extend(
        [
            "",
            "## System & Deterministic Tools",
            "- [`CLAUDE.md`](CLAUDE.md) / [`AGENTS.md`](AGENTS.md) — Zero-hallucination & multimodal engineering protocol",
            "- [`00_system/TRANSLATION_RULES.md`](00_system/TRANSLATION_RULES.md) — 100% complete PDF-to-Obsidian rules",
            "- [`00_system/log.md`](00_system/log.md) — Append-only chronological audit trail (ingests, verifications, refactors)",
            "- [`00_review-inbox.base`](00_review-inbox.base) — Live Obsidian Bases dashboard & `ai-draft` verification inbox",
            "- `00_system/templates/` — Mandatory YAML templates",
            "- `00_system/det-tools/` — `pdf_slicer.py`, `build_index.py`, `vault_check.py`",
        ]
    )

    root_header = (
        "# Engineering Base — Root Hub\n\n"
        "> **Navigation (3-Level Tree):** Read this root hub (`00_engineering-base.md`) -> open the relevant domain hub (`0X_<domain>.md`) -> open the specific category hub (`0X_<category>.md`)."
    )
    if upsert_auto_block(vault / ROOT_INDEX_NAME, root_header, "\n".join(root_rows)):
        updated_files += 1

    print(
        f"Indexed {grand_total} note(s) across {len(domain_dirs)} domains. "
        f"Updated {updated_files} hub file(s) ({created_sub_hubs} new leaf hub(s), {removed_legacy} legacy index.md removed)."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
