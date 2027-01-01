# PDF-to-Obsidian Translation Rules (High-Fidelity Engineering)

Use these rules whenever translating sliced PDF chunks (generated into `raw-work/` via `00_system/det-tools/pdf_slicer.py`) into Obsidian-ready Markdown for `Engineering Base`.

---

## 1. 100% Complete Coverage & Traceability (Zero Silent Omissions)

- **100% complete translation by default.** Every single page in the source PDF (or selected sliced chapter range) MUST be translated — including **all** characteristic curves, **all** 3D/photo/component views, package option addenda, part markings, MSL/reflow ratings, tape-and-reel/Pin-1 quadrant diagrams, revision histories, and support/ESD sections — unless the user **explicitly** specifies pages to exclude.
- **Non-Clean / Webpage-to-PDF Rule (Ask Before Excluding):** Clean manufacturer datasheets, manuals, norms, and books remain 100% complete by default. However, when a source PDF is a **non-clean capture** (such as a webpage printed to PDF containing browser print headers/footers, navigation bars, shopping-cart/UI controls, promo banners, related products, customer reviews, SEO keywords, or footer sitemaps), the LLM **must pause before translating**, list every potentially irrelevant section by page number, and **ask the user to confirm what to keep vs. remove**. Every excluded page or section must still be explicitly anchored in the Markdown (e.g., `<!-- Page N: Excluded by user (reason) -->`) so `vault_check.py --strict` verifies zero accidental omissions.
- **Never curate, skip, or condense on your own.** Do **not** summarize, paraphrase, skip paragraphs, omit worked examples, drop table rows, or replace figures with *"additional curves are in the PDF."* Every visual figure, graph, footprint, photo, and diagram on every page MUST be cropped as a `.png` and embedded.
- **Mandatory per-page anchors (enforced by `vault_check.py`).** Every single page `N` within `source_pages` MUST have a `<!-- Page N -->` anchor on its own line (using the **original PDF page number**, not the chunk's internal 1..4 index). If a page is purely a PDF Table of Contents or intentionally blank, still record it explicitly as `<!-- Page N: Table of Contents -->` or `<!-- Page N: Blank -->` so no page is ever silently missing.
- **Partial translations must be declared explicitly.** If translating only selected chapters/pages of a large manual (e.g., a 600-page MCU reference manual), set `source_pages` to the exact translated range and include `partial_reason: "..."` in YAML frontmatter.
- **Preserve structure & numbering.** Keep exact chapter/section headings (`#`, `##`, `###`, `####`), theorem/example numbering, and footnote markers (`[^1]` or inline notes directly beneath the relevant paragraph/table).
- **Never fabricate or silently alter source content.**
  - If text, a subscript, or a number is genuinely blurry/cut off, write `[ILLEGIBLE — verify on p. N]` instead of guessing.
  - If the source PDF itself appears to contain an erratum or math typo, transcribe it **verbatim** and place a brief `> [!warning] Possible source erratum` callout immediately underneath.
- **No YAML frontmatter in individual chunk files.** `pdf_slicer.py merge` adds unified Obsidian YAML frontmatter automatically (remember to fill in `source_revision` and move the merged note + `assets/` to its final domain folder).

---

## 2. Equations (Obsidian Native MathJax)

Obsidian renders MathJax natively using `$` and `$$` delimiters:

- **Inline math:** `$...$` with **no space immediately inside the dollar signs** (write `$\omega_n = \sqrt{k/m}$`, never `$ \omega_n = \sqrt{k/m} $`).
- **Display math:** `$$` on its own lines above and below the equation.
- **Never** use `\(...\)` or `\[...\]`.
- **Never** leave blank lines inside a `$$ ... $$` block.
- **Equation numbers:** Preserve original equation numbers using `\tag{...}`:
  ```markdown
  $$
  G(s) = \frac{Y(s)}{U(s)} = \frac{K}{\tau s + 1} \tag{4.12}
  $$
  ```
- **Multi-line derivations:** Use `\begin{aligned} ... \end{aligned}` inside `$$ ... $$`.
- **Matrices, vectors, and piecewise functions:** Use `bmatrix`/`pmatrix`, `cases`, and consistent notation (`\mathbf{A}`, `\vec{F}`, `\dot{x}`, `\mathcal{L}\{f(t)\}`).
- **Literal dollar signs in prose:** Escape currency `$` in prose as `\$`.

---

## 3. Tables (Obsidian Native GFM + Raw HTML for Merged Cells)

### A. Standard Tables (no merged cells) -> Native Obsidian GFM Table
- Use standard GFM tables (`| Param | Symbol | Min | Typ | Max | Unit |`).
- Preserve exact units and symbols (`±`, `µ`, `Ω`, `≤`, `≥`, `°C`).
- Inline `$...$` math is allowed inside GFM cells; escape literal `|` as `\|`.
- Keep all table footnotes directly below the table.

### B. Complex Tables with Merged Cells (`colspan` / `rowspan`) -> Native Raw HTML `<table>`
- Use clean `<table>`, `<thead>`, `<tbody>`, `<tr>`, `<th>`, `<td>` with explicit `colspan="..."` and `rowspan="..."`.
- **Critical Obsidian HTML rules:**
  - **No blank lines** anywhere inside `<table>...</table>`.
  - **No Markdown syntax inside HTML cells** (`**bold**`, `[[links]]` will not render). Use HTML tags (`<strong>`, `<em>`, `<code>`, `<sub>`, `<sup>`, `<br>`).
  - Prefer Unicode + HTML (`±`, `µA`, `Ω`, `V<sub>DD</sub>`, `10<sup>-6</sup>`) inside `<td>` cells for consistent rendering in both Live Preview and Reading View.

---

## 4. Diagrams, Plots, Footprints & Schematics (Keep as Image Files)

**Do NOT translate diagrams, plots, footprints, mechanical drawings, timing diagrams, or schematics into ASCII art or Mermaid.** Keep them as crisp `.png` image files.

### File Location & Naming
- Save every figure PNG in the section's `assets/` folder (`<section_dir>/assets/`).
- Collision-free filename convention:
  ```text
  <source_slug>_p<zero_padded_page>_fig<fig_id>.png
  ```
  Examples: `ogata_p142_fig4_12.png`, `drv8353_p018_fig12.png`, `stm32g4_p324_img1.png`.

### Embed Syntax (Standard Markdown Relative Links)
- Always use a **standard Markdown relative link pointing to `assets/...`** (never `../assets/...`, since chunks merge into `<section_dir>/` right next to `assets/`):
  ```markdown
  ![Fig. 4.12: Open-loop Bode plot for lead compensator|650](assets/ogata_p142_fig4_12.png)

  **Figure 4.12:** Open-loop Bode plot for lead compensator (p. 142).
  *Visual index: Magnitude (dB) and phase (deg) vs. frequency $\omega$ (rad/s); shows phase margin $\phi_m = 50^\circ$ at $\omega_{gc} = 12\text{ rad/s}$.*
  ```
- Include the **verbatim source caption** and a 1–2 line `*Visual index: ...*` note underneath so full-text search and LLMs can locate figures while preserving visual fidelity.

### How to Extract / Crop Figures (Flexible — Not Locked to One Tool)
1. **Optional CLI helper (`00_system/det-tools/pdf_slicer.py crop`):**
   ```powershell
   python 00_system/det-tools/pdf_slicer.py crop "<source_pdf>" --page 142 --box 0.08,0.12,0.92,0.48 --dpi 250 -o "<section_dir>/assets/ogata_p142_fig4_12.png"
   ```
   (`--box x0,y0,x1,y1` defaults to normalized `0..1` coordinates; `--unit pt` is also supported.)
2. **Direct Python / PyMuPDF / Pillow extraction:** Extract embedded raster images or crop vector regions directly into `<section_dir>/assets/`.
3. **Deferred manual crop fallback:** Keep the exact Markdown image embed + caption and add immediately beneath:
   ```markdown
   <!-- TODO_CROP: source="book.pdf" page=142 target="assets/ogata_p142_fig4_12.png" desc="Fig. 4.12 Bode plot, upper half of page" -->
   ```

---

## 5. Multi-Chunk, Token Discipline & Overlap Workflow

- **Always slice with `--with-extract` and `--dpi 130`** (`--chunk-size 4 --format png --dpi 130 --with-extract`). This pre-extracts `raw_text.txt`, `detected_tables.md`, and `figure_boxes.json` per 4-page chunk at zero token cost—while keeping final cropped figures in `assets/` at crisp `250 DPI`.
- **Stateless chunk isolation:** For long PDFs (>10 pages), translate **one 4–5 page chunk per fresh context** (into `translated/chunk_XXX_pAAA-BBB.md`) rather than loading 30+ full-page PNGs into a single long conversation, then stitch deterministically via `pdf_slicer.py merge`.
- Read `MANIFEST.md` in `raw-work/<book_slug>/` for exact input files, extract folders, original page ranges, and `translated/` output targets.
- If sliced with `--overlap > 0`, do not duplicate content already transcribed at the end of the previous chunk; use the overlapping page only to complete split sentences, derivations, or tables cleanly.
- Never place `<!-- Page N -->` inside an HTML `<table>` or `$$ ... $$` block.
- After merging and moving the final note + `assets/` into its domain folder (`01_`–`08_`), add semantic `**Related:**` cross-links per [`00_system/GRAPH_RULES.md`](GRAPH_RULES.md) (no `Prev/Next` chains; respect the `> 5` anti-saturation rule), then run `python 00_system/det-tools/build_index.py` (updates all `00_`–`08_` hubs) and `python 00_system/det-tools/vault_check.py --strict`.

---

## 6. Copy-Paste Starter Prompt for Antigravity / Claude Code

```text
Read CLAUDE.md, 00_system/TRANSLATION_RULES.md, and raw-work/<book_slug>/MANIFEST.md.
Translate chunks [e.g. 1 to 3] into their target files under translated/, following every rule strictly (verbatim text, exact page anchors, Obsidian MathJax, GFM/HTML tables, and cropped PNG figures in assets/).
When finished, run `python 00_system/det-tools/pdf_slicer.py status raw-work/<book_slug>` to update MANIFEST.md.
```
