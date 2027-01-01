---
name: engineering-base-pdf-translator
description: >-
  High-fidelity workflow for translating engineering PDFs (datasheets, catalogs,
  textbooks, manuals, norms, papers, and webpage-to-PDF captures) into the
  Engineering Base Obsidian vault (configured via ENGINEERING_BASE_VAULT or
  --vault-root). Use whenever the user asks to translate, ingest, convert, or
  add PDFs into Engineering Base.
---

# Engineering Base PDF Translator

## Overview

End-to-end protocol for converting engineering PDFs into verified, Obsidian-ready Markdown notes inside **Engineering Base** while enforcing zero hallucination, verbatim completeness, native MathJax, HTML/GFM tables, 250-DPI visual crops, and deterministic vault validation.

### Vault & Skill Paths (Portable)

- **Vault Root (`<VAULT_ROOT>`):** First match of `--vault-root`, `$env:ENGINEERING_BASE_VAULT`, the local default in `<SKILL_DIR>\.vault-root`, or the current folder / nearest parent holding `00_engineering-base.md`. If there is no vault yet, ask the user where to create it and run `python "<SKILL_DIR>\scripts\init_vault.py" "<VAULT_ROOT>" --set-default`.
- **Skill Dir (`<SKILL_DIR>`):** The directory containing this `SKILL.md` (helper scripts live in `<SKILL_DIR>\scripts\`).
- **Immutable Raw PDFs:** `<VAULT_ROOT>\raw\<domain>\...` (NEVER edit, rename, or delete files inside `raw/`)
- **Chunk Workspace:** `<VAULT_ROOT>\raw-work\<slug>\`
- **Deterministic Tools (`<VAULT_ROOT>\00_system\det-tools\`):** `pdf_slicer.py`, `build_index.py`, `vault_check.py`
  - The skill bundles a copy of these tools, the rules, and the templates in `<SKILL_DIR>\vault-template\00_system\`. `init_vault.py` copies them into a new vault; the helper scripts use the vault's copy when present and the bundled one otherwise. When running a bundled tool directly, always pass `--vault "<VAULT_ROOT>"` to `build_index.py` and `vault_check.py`.
- **Core Rules & Templates (Single Source of Truth):** the vault's `CLAUDE.md` (if present), `00_system\TRANSLATION_RULES.md`, `00_system\GRAPH_RULES.md`, `00_system\templates\`
- **Domains & Subagent Prompt Reference:** [templates_and_domains.md](./references/templates_and_domains.md)

---

## Workflow

### 1. Intake & Triage

1. Ensure the raw PDF exists untouched inside `raw\<domain>\...` with revision/edition pinned in its filename (e.g. `STM32G474_DS12288_Rev6.pdf`). Copy it there if provided from another folder; never modify originals in `raw\`.
2. Choose the target folder and YAML template from [templates_and_domains.md](./references/templates_and_domains.md):
   - Standalone datasheet / motor / norm / manual -> single `.md` inside its domain category folder + sibling `assets\`.
   - Multi-chapter book or large reference manual -> dedicated subfolder (e.g. `01_mechanical\theory\shigley-11ed-es\`) + shared `assets\`.
3. **Mandatory Decision Gates:**
   - **Non-Clean / Webpage-to-PDF Gate (Pause Required):** Render or inspect initial pages first. If the PDF is a browser capture containing print headers/footers, nav bars, shopping-cart UI, promo banners, related products, reviews, SEO keyword blocks, or sitemaps, **stop before translating**, list every questionable section by page number, and ask the user what to keep vs. remove. Record any user-approved exclusion explicitly as `<!-- Page N: Excluded by user (reason) -->`.
   - **Multi-Chapter Book Gate (Ask First):** Before batch-translating a multi-chapter textbook or manual, ask the user: (a) whether to translate or keep the original language, (b) whether to exclude end-of-chapter problem sets (`Problemas` / `Problems`), and (c) which chapters to translate first.

### 2. Deterministic Slicing

Always slice with `--with-extract` and `--dpi 130` so text, tables, and figure bounding boxes are pre-extracted:

```powershell
python "<VAULT_ROOT>\00_system\det-tools\pdf_slicer.py" slice `
  "<VAULT_ROOT>\raw\<domain>\<path>\<file>.pdf" `
  --all --chunk-size 4 --format png --dpi 130 --with-extract `
  -o "<VAULT_ROOT>\raw-work\<slug>"
```

Use `--pages <range>` instead of `--all` for partial manuals, and always read the generated `MANIFEST.md` to confirm exact chunk directory paths and output filenames (never guess truncated slug directory names).

### 3. Stateless Chunk Translation & 250-DPI Figure Cropping

- **Batching (1 Chunk per Subagent):** For PDFs `> 4–6` pages, spawn stateless `self` subagents (**`Model:` Claude Sonnet** for transcription — pick the Sonnet entry from `swarm{action:"models"}`; if no Claude Sonnet model is enabled on the plan, use `Model: "inherit"`; **1 chunk / 4 pages per subagent**, max `3–4` concurrent). Keeping each subagent to a single 4-page chunk caps image-context growth while preserving full visual verification. Use the self-contained inline-rules prompt in [templates_and_domains.md](./references/templates_and_domains.md) (include a 3–6 line terminology & heading-level anchor block for multi-chunk books/datasheets so parallel chunks stay consistent).
- **Mandatory Inputs per Chunk:** Read `extract\<chunk_id>\{raw_text.txt,detected_tables.md,figure_boxes.json}` (do **not** waste turns re-reading `CLAUDE.md` or `TRANSLATION_RULES.md` inside subagents — all translation rules are inlined in the prompt), and inspect every 130-DPI `chunks\<chunk_id>\pNNN.png` via `read_file`. Treat `raw_text.txt` (reading-order text with heading, `^{sup}`/`_{sub}`, and `[HINTS: ...]` markers) as a draft aid and `pNNN.png` as visual ground truth.
- **Model split:** chunk transcription runs on Sonnet; the orchestrator (main model) keeps intake, per-note review, erratum verification, the H1 + Quick Engineering Summary, and finalize.
- **250-DPI Batch Cropping & Contact-Sheet Inspection:** Crop every diagram, plot, footprint, photo, or cross-section of a chunk in **one** call with [crop_batch.py](./scripts/crop_batch.py). It runs `pdf_slicer.py crop` for each entry of a JSON spec (`[{"page": N, "box": "x0,y0,x1,y1", "out": "<source_slug>_p<NNN>_fig<id>.png"}, ...]`, optional `"unit": "pt"` / `"pad"`) into the target note's `assets\` directory, then writes labelled contact sheet(s) (≤ 1560 px, 4 crops each, red border drawn outside each crop so clipped edges show):

```powershell
python "<SKILL_DIR>\scripts\crop_batch.py" `
  "<raw_pdf>" --spec "<section_work_dir>\crop_specs\<chunk_id>.json" `
  --assets-dir "<target_note_dir>\assets" `
  --sheet "<section_work_dir>\crop_sheets\<chunk_id>.png"
```

Visually verify **every** crop by reading the contact sheet(s) via `read_file` (one Read per sheet, not per crop). Re-crop immediately if any axis, label, or curve is clipped or if adjacent text intrudes: rerun with a spec holding only the fixed entries and read the new sheet. Open an individual crop only when a detail is too small to judge on the sheet. Keep specs and sheets in `raw-work\`, never in `assets\`. The last re-crop round must always be re-read; if a subagent reports that it skipped this, the orchestrator checks those crops.

- **Parallel Safety:** sibling subagents share `crop_specs\`, `crop_sheets\`, and `assets\`. Every extra file starts with the chunk id (`<chunk_id>_fix1.json`, never `fix.json`), and subagents never delete files.

- **Markdown Rules inside `translated\<chunk_id>.md`:**
  - **No YAML frontmatter** in chunk files.
  - **100% verbatim fidelity** in target language (or original language when specified); preserve every table row, column, footnote, unit, and number.
  - Every page starts with `<!-- Page N -->` on its own line (never inside `<table>` or `$$...$$`). Only a page that is purely a table of contents gets `<!-- Page N: Table of Contents -->`; a mixed page gets the plain anchor and its other content in full.
  - Heading level follows the section number (`## 1`, `### 1.1`, `#### 1.1.1`, ...); no H1 in chunks; figure/table titles are bold text.
  - Cross-references are plain text, never links to in-document anchors.
  - Obsidian MathJax only: `$...$` (no inner spaces), display `$$` delimiters on their own lines (no internal blank lines, `\tag{...}` for numbered equations), never `\(` or `\[`.
  - Use GFM tables when flat, or raw HTML `<table>` ONLY when cells merge (`colspan`/`rowspan`) — inside `<table>...</table>`, leave zero blank lines and use `<sub>`, `<sup>`, `<strong>`, `<br>`.
  - Flag illegible text as `[ILLEGIBLE — verify on p. N]` and printed source typos verbatim with `> [!warning] Possible source erratum` beneath, based only on what is visible on the page.
  - Embed images with relative links `![Caption|650](assets/<source_slug>_p<NNN>_fig<id>.png)`, followed by verbatim caption and `*Visual index: ...*`. Values read off a plot are marked approximate (`~`) and stay in that line.
  - Count the rows of long tables against the page image.
- **Before merging:** run [normalize_chunks.py](./scripts/normalize_chunks.py) on `translated\` (fixes numbered heading levels, one-line `$$...$$`, and dead in-document links; use `--skip-headings` or `--base-level` for books whose headings do not follow section numbering), then `./scripts/finalize_note.py check-chunk`. Verify every erratum callout against the source PDF text or page image, and delete false ones.

```powershell
python "<SKILL_DIR>\scripts\normalize_chunks.py" `
  "<section_work_dir>\translated" --check
```

Run it without `--check` to apply the fixes.

### 4. Merge, Finalize Frontmatter, Log, Rebuild Hubs & Validate

Run [finalize_note.py](./scripts/finalize_note.py) `finalize` to deterministically merge chunks, inject template-compliant YAML frontmatter, append an entry to `00_system\log.md` (unless `--skip-log`), regenerate all 3-level `00_`–`08_` hubs (`build_index.py`), and pass `vault_check.py --strict`:

```powershell
python "<SKILL_DIR>\scripts\finalize_note.py" finalize `
  --section-dir "<VAULT_ROOT>\raw-work\<slug>\<section_dir>" `
  --output "<VAULT_ROOT>\<domain>\<subpath>\<note>.md" `
  --type theory `
  --domain mechanical `
  --title "Title" `
  --source-pdf "raw/<domain>/<path>/<file>.pdf" `
  --source-revision "Edition / Rev" `
  --source-pages "1-56" `
  --tags "mechanical,theory"
```

Confirm exit code `0` with zero errors, zero warnings, and zero unresolved markers (`status: ai-draft`).

Then add **Semantic Graph Cross-Links** per `00_system\GRAPH_RULES.md`:
- Append a delimited footer block (`<!-- CROSS-LINKS:START -->` / `---` / `**Related:** ...` / `<!-- CROSS-LINKS:END -->`) to each new curated note using **standard Markdown relative `.md` links** (never `[[wikilinks]]`).
- Follow the **2–6 link budget** (max ~8 for cross-domain pivot chapters), the **design-question test**, the **no-competitor-links** rule, and the **`> 5` anti-saturation rule** (theory chapters link to the category hub `0X_<category>.md` instead of individual MPNs whenever a category has `> 5` notes; audit existing theory chapters when a category crosses `> 5`).
- Re-run `python "<VAULT_ROOT>\00_system\det-tools\vault_check.py" --strict` to verify zero broken links and check the updated `Cross-link coverage` count.

### 5. Report

Return clickable `file://` links to the merged Markdown note, the `assets\` directory, and the exact `build_index.py` + `vault_check.py --strict` output counts (including `Cross-link coverage`).

---

## Utility Script Reference (`scripts/finalize_note.py`)

All commands write clean terminal summaries (plus optional `--report <path.json>`). Set `$env:ENGINEERING_BASE_VAULT` or pass `--vault-root` to target any vault location (full lookup order in `scripts\vault_paths.py`).

### `check-chunk`

Validates translated chunks before merging (no frontmatter, no `\(`/`\[`, balanced `$$` with no internal blank lines, no blank lines inside `<table>`, no `<!-- Page N -->` inside math/tables, expected page coverage, and all `assets/...` links present on disk):

```powershell
python "<SKILL_DIR>\scripts\finalize_note.py" check-chunk `
  --chunks "<VAULT_ROOT>\raw-work\<slug>\<section_dir>\translated" `
  --assets-dir "<VAULT_ROOT>\<domain>\<subpath>\assets" `
  --expect-pages "1-56"
```

### `finalize`

Merges chunks via `pdf_slicer.py merge`, writes exact `00_system\templates\<type>.md` YAML frontmatter, runs `build_index.py` (unless `--skip-index`), validates with `vault_check.py --strict` (unless `--skip-check`; requires the `raw/` PDF of the note being finalized, and only summarizes in one line the PDFs of other notes missing on this machine), appends an `ingest` entry to `00_system\log.md` only after validation passes (unless `--skip-log`; pass optional `--log-note`), and refreshes local `qmd` BM25 search if installed (`--skip-qmd` to skip; pass `--qmd-embed` to also run `qmd embed -c engineering-base --timeout 0`, otherwise a reminder is printed so new notes enter vector search after your batch). Accepts template-specific flags (`--category`, `--mpn`, `--manufacturer`, `--vendor-or-manufacturer`, `--vendor-or-project`, `--package`, `--standard`, `--standard-code`, `--material`, `--authors`, `--venue`, `--year`, `--doi`, `--source-url`, `--partial-reason`), `--meta-json`, and repeatable `--extra key=value`.

### `crop_batch.py`

Separate script ([crop_batch.py](./scripts/crop_batch.py)): batch 250-DPI crops from a JSON spec via `pdf_slicer.py crop`, then labelled contact sheet(s) for one-Read visual verification (`--spec`, `--assets-dir`, `--sheet`, `--dpi`). Exit code `1` if any crop fails.

### `normalize_chunks.py`

Separate script ([normalize_chunks.py](./scripts/normalize_chunks.py)): deterministic, idempotent cleanup of `chunk_*.md` files (`--check`, `--base-level`, `--skip-headings`). Skips fenced code and never changes unnumbered headings.

### `log`

Appends a chronological entry (`## [YYYY-MM-DD] <action> | <title>`) to `00_system\log.md` without rewriting historical entries (`--action init|ingest|verify|refactor|lint|decision`, `--title`, repeatable `--details`).

---

## Common Mistakes & PowerShell Gotchas

- **PowerShell 5.1 operators:** Windows PowerShell does not support `&&` and breaks on unescaped `&` (such as `"Budynas & Nisbett"`) inside inline `python -c "..."`. Chain commands with `;` or pipe via `@' ... '@ | python -`.
- **`pdf_slicer.py merge` flags:** `pdf_slicer.py merge` does **not** accept `--title`; always set title and metadata via `finalize_note.py finalize`.
- **Full-page raster overlays in textbooks:** `figure_boxes.json` in textbook PDFs often lists full-page background rasters or merged multi-figure blocks. Always verify against `pNNN.png` and inspect every 250-DPI crop on its `crop_batch.py` contact sheet.
- **Never edit hubs or `raw/` manually:** Regenerate `00_`–`08_` hubs exclusively through `build_index.py` (`finalize_note.py finalize`), and keep `raw/` read-only.
