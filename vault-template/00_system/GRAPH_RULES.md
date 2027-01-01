# Engineering Base — Obsidian Graph & Cross-Linking Rules

These rules govern how notes inside **Engineering Base** (`01_`–`08_`) link to one another so the Obsidian Graph View stays clean, informative, and free of "hairball" clutter as the vault scales.

---

## 1. Two-Layer Graph Architecture

1. **Structural Tree (`00_`–`08_` Hubs):**
   - Maintained exclusively by `python 00_system/det-tools/build_index.py` (3-level hierarchy: `00_engineering-base.md` → `0X_<domain>.md` → `0X_<category>.md`).
   - Never add manual `hub → note` tables outside `<!-- AUTO-INDEX:START --> ... <!-- AUTO-INDEX:END -->`.
2. **Semantic Cross-Links (`Related`):**
   - Added inside a delimited footer block at the end of curated content notes:
     ```markdown
     <!-- CROSS-LINKS:START -->
     ---
     **Related:** [Companion Part](../category/part-note.md) · [Governing Theory](../../theory/book/ch01.md)
     <!-- CROSS-LINKS:END -->
     ```
   - **No `Navigation` (`Prev` / `Next`) chains** in books or multi-part chapters; chapter order already lives in each book's hub table (`0X_<book>.md`).
   - Always use **standard Markdown relative links** to `.md` files (never `[[wikilinks]]`), so `vault_check.py --strict` verifies every link.

---

## 2. High-Signal Linking Criterion & Anti-Saturation Rule

- **Design-question test:** Only add a link if it answers a real engineering need (*"While designing or debugging with this note, which other note must I open?"*). Never link on superficial keyword overlap.
- **Per-note budget:** Aim for **2–6 `Related` links** per note (max ~8 for cross-domain pivot chapters).
- **Anti-Saturation Rule (`> 5` threshold for 1-to-many relationships):**
  - Every **component / COTS datasheet** always links directly to its governing **theory chapter(s)** (`1–2` links) and its direct **circuit/assembly companions** (e.g., BMS IC ↔ protection MOSFET; motor ↔ driver/coupling).
  - A **theory chapter** links directly to individual component datasheets **only when that category has `≤ 5` notes**.
  - When a category has **`> 5` notes** (e.g., `power-regulators/`, `sensors-and-ics/`, COTS motors), the theory chapter links to the **category hub** (`0X_<category>.md`) instead of listing every MPN, preventing hub-spoke bloat in the chapter note while keeping the full bidirectional graph intact in Obsidian.
  - Never link competing parts directly to each other in their datasheets; component comparisons belong in `06_research-and-literature/` trade studies.

---

## 3. Per-Domain Cross-Linking Matrix (`01_`–`08_`)

| Note Type / Domain | What It Links To (`Related`) | Notes |
| :--- | :--- | :--- |
| **Theory / Books** (`theory/`) | Governing `norms/`, equivalent chapters in **other books/courses** (e.g., Shigley ↔ `1MTR03`, Practical Electronics ↔ Ogata), key `manuals/`, and category hubs (`> 5` parts) or direct parts (`≤ 5` parts) | No `Prev/Next` chains |
| **Components / COTS** (`components/`, `commercial-parts/`) | 1–2 governing theory chapters + direct circuit/assembly companions + applicable `norms/` | Never link competitors directly |
| **Manuals / App Notes** (`manuals/`) | Governing theory chapters + component families that apply the note | — |
| **Norms** (`norms/`) | Related parts of the same standard (`IEC 61724-2 ↔ -3`) + theory & design rules (`pcb-design-rules/`, DFM) | — |
| **Embedded & Interfaces** (`04_`) | MCU datasheet (`02_`) ↔ bus spec (`SPI`/`I2C`/`CAN`) ↔ sensors/actuators using that bus | — |
| **CV & ML** (`05_`) | Camera/optics datasheet ↔ calibration/geometry theory ↔ pipeline/paper (`06_`) | — |
| **Papers & Trade Studies** (`06_`) | All evaluated components + theory/norm defining the selection criteria | Act as bridge nodes between alternatives |
| **Lessons Learned** (`07_`) | Exact failed component + root-cause theory/norm + verified fix/subcircuit | High-value bridge: failure ↔ theory ↔ part |
| **System Integration** (`08_`) | Integrated subsystems: power (`02_`), actuators/structure (`01_`), control (`03_`), EMC/grounding (`02_`, `07_`) | Cross-domain integrator nodes |

---

## 4. Obsidian Graph View Filter (`.obsidian/graph.json`)

Keep the default graph search filter set to hide system/template clutter:

```text
-path:00_system -file:CLAUDE -file:AGENTS
```

---

## 5. Verification

Run `python 00_system/det-tools/vault_check.py --strict`:
- Broken relative `.md` links fail `--strict` as `[ERROR]`.
- `Cross-link coverage: X / Y notes with outgoing .md links (Z unlinked)` is reported as an informational metric without failing `--strict`.
