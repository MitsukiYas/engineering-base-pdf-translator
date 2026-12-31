# Engineering Base: Domains, YAML Templates & Subagent Prompt

## 1. Vault Domain Layout (`C:\Users\Mitsuki\Documents\Engineering Base`)

Every PDF stored under `raw\<domain>\...` stays immutable. Its translated Markdown note lives under the matching `01_`–`08_` directory:

| Prefix | Domain Folder | Typical PDF Sources (`raw/...`) | Default Subfolders |
| :--- | :--- | :--- | :--- |
| `01_` | `01_mechanical` | Stepper/BLDC catalogs, bearings, gears, Shigley/textbooks, CAD/tolerance norms | `theory/`, `manuals/`, `norms/`, `commercial-parts/` |
| `02_` | `02_electrical-and-pcb` | IC/MOSFET/regulator/inductor/battery datasheets, app notes, IPC norms | `theory/`, `manuals/`, `norms/`, `components/` |
| `03_` | `03_control-and-dynamics` | Ogata/Åström textbooks, PID/LQR/MPC notes, motor-control manuals | `theory/`, `manuals/`, `norms/` |
| `04_` | `04_embedded-and-interfaces` | MCU reference manuals (STM32/nRF/ESP32), bus specs (SPI/CAN/I2C), MISRA C | `theory/`, `manuals/`, `norms/` |
| `05_` | `05_cv-and-ml` | Camera/optics datasheets, SLAM/vision textbooks, OpenCV/ONNX docs | `theory/`, `manuals/`, `norms/` |
| `06_` | `06_research-and-literature` | Academic papers, theses, arXiv/IEEE PDFs | `papers/` |
| `07_` | `07_lessons-learned` | Post-mortems, debugging notes, fabrication gotchas | — |
| `08_` | `08_system-integration` | System architecture, wire harnesses, trade studies | — |

Auto-generated 3-level hubs (`00_engineering-base.md`, `0X_<domain>.md`, `0X_<category>.md`) are rebuilt exclusively by `00_system\det-tools\build_index.py`.

---

## 2. YAML Frontmatter Schemas (`00_system/templates/`)

Use `finalize_note.py finalize --type <type>` to write the matching frontmatter schema automatically.

### `theory`
```yaml
---
type: theory
domain: "mechanical"        # mechanical | electrical | control | embedded | cv-ml
title: ""
source_pdf: "raw/01_mechanical/theory/..."
source_revision: ""
source_pages: "1-56"
status: ai-draft
last_verified: ""
tags: [mechanical, theory]
---
```

### `electronic-component`
```yaml
---
type: electronic-component
category: ""                # mcu | mosfet | gate-driver | regulator | rf-antenna | sensor | ic
mpn: ""
manufacturer: ""
package: ""
source_pdf: "raw/02_electrical-and-pcb/..."
source_revision: ""
source_pages: ""
source_url: ""
status: ai-draft
last_verified: ""
tags: [electrical, component]
---
```

### `mechanical-part`
```yaml
---
type: mechanical-part
category: ""                # fastener | shaft | bearing | hub | coupling | motor | gearbox
mpn: ""
vendor_or_manufacturer: ""
standard: ""
material: ""
source_pdf: "raw/01_mechanical/..."
source_revision: ""
source_pages: ""
source_url: ""
status: ai-draft
last_verified: ""
tags: [mechanical, cots]
---
```

### `manual` / `norm` / `paper`
- `manual`: `type`, `domain`, `title`, `vendor_or_project`, `source_pdf`, `source_revision`, `source_pages`, `source_url`, `status`, `last_verified`, `tags`
- `norm`: `type`, `domain`, `standard_code`, `title`, `source_pdf`, `source_revision`, `source_pages`, `status`, `last_verified`, `tags`
- `paper`: `type`, `title`, `authors`, `venue`, `year`, `doi`, `source_pdf`, `source_revision`, `status`, `last_verified`, `tags`

---

## 3. Stateless Subagent Prompt Template (`TypeName: "self"`, `Model:` Claude Sonnet, else `"inherit"`)

Copy and fill `<...>` placeholders when fanning out **1 chunk (`4` pages) per fresh subagent** (max `3–4` concurrent). All mandatory rules from `CLAUDE.md` and `TRANSLATION_RULES.md` are inlined below so subagents do not waste turns reading full vault docs:

```text
You are translating chunk <CHUNK_ID> (pages <PAGE_RANGE>) of <SOURCE_TITLE> into Obsidian Markdown for Engineering Base.

Source PDF (read-only): <RAW_PDF_PATH>
Work dir: <SECTION_WORK_DIR>
Final assets dir (save 250-DPI crops here): <TARGET_ASSETS_DIR>
Output file: <SECTION_WORK_DIR>\translated\<CHUNK_ID>.md
Language: <LANGUAGE_INSTRUCTION>
Continuity anchors (keep consistent with sibling chunks): <HEADING_LEVELS_AND_KEY_TERMS_OR_NONE>

Inputs to read (do NOT read CLAUDE.md or TRANSLATION_RULES.md; all rules are inlined below):
1. Read extract\<CHUNK_ID>\{raw_text.txt,detected_tables.md,figure_boxes.json}.
   Note: raw_text.txt includes reading-order text, heading hints (#/##/###), ^{sup}/_{sub} hints, and [HINTS: ...] flags as a draft aid; ALWAYS verify every symbol, equation, table, and layout against pNNN.png as ground truth.
2. Inspect EVERY chunks\<CHUNK_ID>\pNNN.png (130 DPI) via read_file.

250-DPI Figure Cropping:
3. Visually verify every diagram, plot, curve, footprint, photo, 3D view, or schematic against pNNN.png (never turn visuals into ASCII art or Mermaid; ignore any decorative/background overlays). Write ALL of this chunk's crops into one JSON spec, <SECTION_WORK_DIR>\crop_specs\<CHUNK_ID>.json:
   [{"page": <N>, "box": "<x0,y0,x1,y1>", "out": "<SOURCE_SLUG>_p<NNN>_fig<id>.png"}, ...]
   (box is normalized 0..1 page fractions by default; add "unit": "pt" for PDF points as given in figure_boxes.json; optional "pad"). Then crop them all at 250 DPI in ONE call:
   python "C:\Users\Mitsuki\.agents\skills\engineering-base-pdf-translator\scripts\crop_batch.py" "<RAW_PDF_PATH>" --spec "<SECTION_WORK_DIR>\crop_specs\<CHUNK_ID>.json" --assets-dir "<TARGET_ASSETS_DIR>" --sheet "<SECTION_WORK_DIR>\crop_sheets\<CHUNK_ID>.png"
4. Visually inspect EVERY crop by reading the contact sheet(s) it prints (<CHUNK_ID>.png, or <CHUNK_ID>_1.png, _2.png ... when there are more than 4 crops) via read_file — one Read per sheet, NOT one per crop. Each crop sits inside a red border drawn outside its edges: re-crop immediately if any axis, label, curve, or border touches that red line or adjacent text intrudes, by rerunning crop_batch.py with a spec holding only the fixed entries, then read the new sheet. Open an individual crop only if a detail is too small to judge on the sheet.
5. Before finishing, read every contact sheet from your LAST re-crop round. Never report a crop as clean without having seen its final version.

Parallel Safety (sibling subagents share this work dir and assets dir):
- Every extra file you write (re-crop specs, sheets, helper scripts) MUST start with <CHUNK_ID>, e.g. <CHUNK_ID>_fix1.json / <CHUNK_ID>_fix1.png. Never use generic names such as fix.json, and never read, run, or overwrite a file that belongs to another chunk.
- NEVER delete files (no rm, no cleanup); leave leftovers in place. Edit only your output .md, your specs/sheets, and your crops; never touch raw\.

Mandatory Translation Rules (100% Verbatim, Zero Hallucination):
- NO YAML frontmatter in translated\<CHUNK_ID>.md.
- 100% verbatim completeness: never summarize, paraphrase, skip paragraphs, drop table rows, omit footnotes, or skip curves/addenda/markings/revision tables.
- Page anchors: start EVERY original PDF page N with `<!-- Page N -->` on its own line (never inside <table> or $$...$$). For intentionally blank or pure-TOC pages, write `<!-- Page N: Blank -->` or `<!-- Page N: Table of Contents -->`. A page holding a TOC AND other content gets a plain `<!-- Page N -->`, then `*Table of Contents (navigation only; not transcribed).*`, then the other content in full.
- Headings: never write an H1 (the orchestrator adds it). Level follows the printed section number: `## 1`, `### 1.1`, `#### 1.1.1`, `##### 1.1.1.1`, `###### 1.1.1.1.1`; a "(continued)" heading keeps the level of the section it continues; unnumbered blocks (e.g. PACKAGE OUTLINE) use `##`; figure and table titles are bold text, not headings. For books with other numbering, the continuity anchors above take precedence.
- Cross-references (Equation 1, Table 8-1, Figure 7-1, Section 8.2) are plain text, never Markdown links to in-document anchors.
- If sliced with overlap, use overlapping pages only to finish split sentences/tables/derivations without duplicating content.
- Unreadable / errata: mark genuinely unreadable text as `[ILLEGIBLE — verify on p. N]` (never guess). Transcribe source typos verbatim and add `> [!warning] Possible source erratum` immediately underneath. Flag only a typo or contradiction visible on your pages, quote the exact printed text, and never silently correct it. If something seems missing (e.g. a footnote), say it may be on an adjacent page instead of flagging an erratum.
- Obsidian MathJax: inline `$...$` (no inner spaces); display math with the opening `$$`, the formula, and the closing `$$` each on their own line, never `$$...$$` on one line (no internal blank lines, `\tag{...}` for equation numbers, `\begin{aligned}...\end{aligned}` for multi-line); NEVER `\(` or `\[`; escape literal currency `$` in prose as `\$`.
- Tables: flat tables -> GFM (`| ... |`, escape literal `|` as `\|`, keep footnotes directly below). Count the rows of long tables against pNNN.png. Merged cells (`colspan`/`rowspan`) -> raw HTML `<table>` with ZERO blank lines inside `<table>...</table>` and NO Markdown syntax inside cells (use `<strong>`, `<em>`, `<code>`, `<sub>`, `<sup>`, `<br>`, Unicode `±`, `µ`, `Ω`, `≤`, `≥`, `°C`).
- Figures: embed with relative path `![Caption|650](assets/<SOURCE_SLUG>_p<NNN>_fig<id>.png)`, followed by verbatim caption and a 1–2 line `*Visual index: ...*` summary of axes/curves/content. Values read off a plot appear only in that line and are marked approximate (`~`).
```
