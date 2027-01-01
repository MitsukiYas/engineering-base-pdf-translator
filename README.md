# Engineering Base PDF Translator

Skill para Claude Code que convierte PDF de ingeniería (hojas de datos, manuales, normas, libros y papers) en notas de Obsidian. Cada nota conserva el texto completo, las tablas, las ecuaciones y las figuras, e indica de qué página del PDF salió cada parte.

El agente transcribe. Lo que se puede comprobar con reglas fijas (páginas faltantes, imágenes, enlaces, formato) lo hacen scripts de Python, que dan siempre el mismo resultado y no gastan tokens.

El repositorio incluye todo lo necesario para crear un vault desde cero: scripts, reglas de traducción y plantillas.

## Cómo funciona

```mermaid
flowchart LR
    A[PDF original] --> B[División en partes<br/>de 4 páginas]
    B --> C[Transcripción<br/>y recorte de figuras]
    C --> D[Revisión<br/>con scripts]
    D --> E[Nota unida<br/>con metadatos]
    E --> F[Índices<br/>y enlaces]
```

1. **PDF original.** Se guarda en `raw/` con su revisión en el nombre y no se modifica.
2. **División.** `pdf_slicer.py` separa el PDF en partes de 4 páginas. De cada una genera las imágenes a 130 DPI, el texto, las tablas detectadas y la posición de las figuras. Con partes cortas, cada agente puede mirar todas sus páginas sin saturar su contexto, y si una sale mal se repite solo esa.
3. **Transcripción.** Un subagente por parte, con 3 o 4 a la vez como máximo. El texto extraído sirve de borrador; si no coincide con la imagen de la página, manda la imagen. Las figuras se recortan a 250 DPI.
4. **Revisión.** `normalize_chunks.py` corrige el formato y `finalize_note.py check-chunk` comprueba páginas, tablas, fórmulas e imágenes.
5. **Nota final.** `finalize_note.py finalize` une las partes, agrega los metadatos, actualiza los índices y audita el vault. La nota queda como `ai-draft` hasta que una persona la compara con el PDF.
6. **Enlaces.** El agente conecta la nota con otras según `GRAPH_RULES.md`.

Las instrucciones completas para el agente están en [SKILL.md](SKILL.md).

## Instalación

Necesitas Claude Code y Python 3. Lo probé en Windows 11 con Python 3.12; en macOS y Linux no está probado, y los ejemplos de `SKILL.md` usan PowerShell.

```powershell
git clone https://github.com/MitsukiYas/engineering-base-pdf-translator.git "$HOME\.claude\skills\engineering-base-pdf-translator"
```

```powershell
python -m pip install -r "$HOME\.claude\skills\engineering-base-pdf-translator\requirements.txt"
```

Crea el vault y guárdalo como predeterminado en esta computadora:

```powershell
python "$HOME\.claude\skills\engineering-base-pdf-translator\scripts\init_vault.py" "C:\ruta\a\MiVault" --set-default
```

[QMD](https://github.com/tobi/qmd) es opcional. Si está instalado, `finalize` actualiza también el índice de búsqueda local.

## Uso

Pídele a Claude Code que traduzca un PDF:

```text
/engineering-base-pdf-translator Traduce C:\Descargas\lmr36520.pdf al vault
```

El agente pregunta antes de seguir en dos casos:

- **El PDF es una página web impresa**, con menús, anuncios o reseñas: lista lo dudoso y pregunta qué conservar.
- **Es un libro o un manual de varios capítulos:** pregunta el idioma, si se incluyen los problemas y por qué capítulos empezar.

## Estructura

```text
SKILL.md                         Instrucciones para el agente
references/
  templates_and_domains.md       Dominios, metadatos y prompt de los subagentes
scripts/
  init_vault.py                  Crea un vault
  crop_batch.py                  Recorta las figuras de una parte
  normalize_chunks.py            Corrige el formato de las partes
  finalize_note.py               Revisa, une y registra la nota
  vault_paths.py                 Ubica el vault y las herramientas
vault-template/00_system/        Lo que init_vault.py copia a un vault nuevo
  det-tools/                     pdf_slicer.py, build_index.py, vault_check.py
  templates/                     Plantillas de metadatos por tipo de nota
  TRANSLATION_RULES.md           Reglas de transcripción
  GRAPH_RULES.md                 Reglas para enlazar notas
```

Un vault nuevo queda así:

```text
00_engineering-base.md           Índice principal (generado)
00_system/                       Herramientas, reglas, plantillas y log.md
01_mechanical/ … 08_system-integration/
raw/                             PDF originales
raw-work/                        Archivos intermedios
```

## Scripts

Todos aceptan `--help`.

### `init_vault.py`

`init_vault.py <carpeta> [--set-default]`

Crea las carpetas, copia `00_system/` y genera los índices. No sobrescribe archivos existentes, y se detiene si la carpeta tiene contenido y no es un vault de este proyecto. `--set-default` guarda la ruta en `.vault-root`, un archivo local que Git ignora.

### `pdf_slicer.py`

| Comando | Qué hace |
| :--- | :--- |
| `toc <pdf>` | Muestra los capítulos del PDF e indica si tiene texto o es un escaneo |
| `slice <pdf>` | Divide el PDF y crea `MANIFEST.md` con la lista de partes |
| `crop <pdf>` | Recorta una región de una página a PNG |
| `status <carpeta>` | Actualiza en `MANIFEST.md` qué partes ya están traducidas |
| `merge <carpeta>` | Une las partes traducidas en una nota |

Opciones principales de `slice`:

- **Qué dividir (obligatorio, una de estas):** `--all`, `--pages 15-42,60-75`, `--chapters 2,4,6-8` o `--all-chapters`
- **Cómo:** `--chunk-size` (4), `--overlap` (0), `--format pdf|png|both` (`pdf`), `--dpi` (130)
- **Extracción previa:** `--with-extract` genera `raw_text.txt`, `detected_tables.md` y `figure_boxes.json`

La skill usa `--chunk-size 4 --format png --dpi 130 --with-extract`.

### `crop_batch.py`

`crop_batch.py <pdf> --spec recortes.json --assets-dir <carpeta> --sheet <hoja.png> [--dpi 250]`

Recorta todas las figuras de una parte en una sola llamada y arma hojas de contacto con hasta 4 recortes cada una. Así el agente revisa varias figuras con una sola lectura. El borde rojo queda fuera del recorte, para notar si se cortó un eje o una etiqueta.

```json
[{"page": 4, "box": "0.08,0.10,0.48,0.38", "out": "slug_p004_fig1.png"}]
```

`box` va de 0 a 1 respecto de la página; con `"unit": "pt"` se usan puntos del PDF.

### `normalize_chunks.py`

`normalize_chunks.py <carpeta> [--check] [--base-level 2] [--skip-headings]`

Ajusta el nivel de los títulos numerados, separa las ecuaciones `$$...$$` escritas en una línea y quita los enlaces internos que no llevan a nada. `--check` muestra los cambios sin aplicarlos.

### `finalize_note.py`

| Comando | Qué hace |
| :--- | :--- |
| `check-chunk` | Revisa las partes antes de unirlas: páginas, fórmulas, tablas HTML e imágenes |
| `finalize` | Une las partes, escribe los metadatos, regenera los índices, audita el vault y registra el ingreso en `log.md` |
| `log` | Agrega una entrada a `log.md` sin tocar las anteriores |

Ejemplo de `finalize`:

```powershell
python scripts\finalize_note.py finalize `
  --section-dir "<vault>\raw-work\<pdf>\<sección>" `
  --output "<vault>\02_electrical-and-pcb\components\power-regulators\ti-lmr36520.md" `
  --type electronic-component --mpn "LMR36520" --manufacturer "Texas Instruments" `
  --source-pdf "raw/02_electrical-and-pcb/datasheets/<archivo>.pdf" `
  --source-revision "<revisión>" --source-pages "<rango>"
```

- **Tipos de nota (`--type`):** `theory`, `electronic-component`, `mechanical-part`, `manual`, `norm`, `paper`
- **Traducciones parciales:** `--partial-reason` declara por qué no se tradujo todo el PDF
- **Omitir pasos:** `--skip-index`, `--skip-check`, `--skip-log`, `--skip-qmd`
- **Búsqueda semántica:** `--qmd-embed` actualiza también los vectores de QMD

### `build_index.py`

`build_index.py --vault <vault>`

Genera los índices en tres niveles: vault, dominio y categoría. Solo reemplaza el bloque entre `AUTO-INDEX:START` y `AUTO-INDEX:END`.

> [!WARNING]
> Borra los archivos `index.md` de la raíz del vault y de las carpetas `01_` a `08_`, porque eran el formato de índice anterior. No lo ejecutes sobre un vault que los use para otra cosa.

### `vault_check.py`

`vault_check.py --vault <vault> [--strict]`

Busca enlaces e imágenes rotos, notas fuera de los índices, páginas sin traducir, PDF de origen faltantes, tablas HTML mal formadas y marcas pendientes como `[ILLEGIBLE` o `TODO_CROP`. Con `--strict`, las advertencias y las marcas también cuentan como fallo.

- `--raw-required-for <nota>` exige el PDF solo de esa nota; sirve si los demás están en otra computadora.
- `--require-raw` avisa de todos los PDF faltantes aunque no exista `raw/`.

## Qué vault y qué herramientas se usan

`crop_batch.py` y `finalize_note.py` buscan el vault en este orden:

1. `--vault-root`
2. La variable de entorno `ENGINEERING_BASE_VAULT`
3. `.vault-root`, en la carpeta de la skill
4. La carpeta actual, o la superior más cercana que tenga `00_engineering-base.md`

Si el vault tiene su propia copia de las herramientas en `00_system/det-tools/`, se usa esa; si no, la incluida en la skill. Por eso, actualizar la skill no actualiza los vaults ya creados: hay que copiar los archivos a mano.

## Límites

- Los scripts no detectan un número mal copiado. Compara la nota con el PDF antes de usar un valor en un diseño.
- No se ha medido la tasa de error de las transcripciones.
- Los ocho dominios y sus nombres están fijos en el código y orientados a mecatrónica.
- El índice principal enlaza a `CLAUDE.md`, `AGENTS.md` y `00_review-inbox.base`, que no se incluyen. En un vault nuevo esos enlaces quedan vacíos hasta que los crees.
- Este repositorio no incluye PDF ni notas traducidas. Antes de traducir o compartir un documento, revisa si sus derechos lo permiten.

## Licencia

[MIT](LICENSE): puedes usar, modificar y distribuir este código, también con fines comerciales, si conservas el aviso de autoría.

Los scripts usan [PyMuPDF](https://pymupdf.readthedocs.io/), que se instala aparte y tiene su propia licencia (AGPL o comercial). Revísala si vas a distribuir un producto que lo incluya.
