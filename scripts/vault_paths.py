"""Shared path resolution for the skill scripts (stdlib-only).

Vault root, first match wins:
  1. --vault-root
  2. ENGINEERING_BASE_VAULT environment variable
  3. <skill>/.vault-root (local, git-ignored; written by init_vault.py --set-default)
  4. The current directory or the nearest parent that holds 00_engineering-base.md

Deterministic tools (pdf_slicer.py, build_index.py, vault_check.py): the vault's own
00_system/det-tools/ copy if it exists, otherwise the copy bundled in vault-template/.
"""

from __future__ import annotations

import os
from pathlib import Path

SKILL_DIR = Path(__file__).resolve().parents[1]
TEMPLATE_DIR = SKILL_DIR / "vault-template"
LOCAL_DEFAULT = SKILL_DIR / ".vault-root"
ROOT_HUB = "00_engineering-base.md"


def resolve_vault_root(cli_value: str | None = None) -> Path | None:
    """Return the vault root, or None if nothing identifies one."""
    if cli_value:
        return Path(cli_value).expanduser().resolve()
    env = os.environ.get("ENGINEERING_BASE_VAULT", "").strip()
    if env:
        return Path(env).expanduser().resolve()
    if LOCAL_DEFAULT.is_file():
        saved = LOCAL_DEFAULT.read_text(encoding="utf-8-sig").strip()
        if saved:
            return Path(saved).resolve()
    cwd = Path.cwd().resolve()
    for folder in (cwd, *cwd.parents):
        if (folder / ROOT_HUB).is_file():
            return folder
    return None


NO_VAULT_MSG = (
    "ERROR: no vault found. Pass --vault-root, set ENGINEERING_BASE_VAULT, run from inside the vault, "
    "or create one with init_vault.py."
)


def find_tool(name: str, vault_root: Path | None) -> Path:
    """Return the vault's copy of a det-tool, or the bundled one."""
    if vault_root is not None:
        own = vault_root / "00_system" / "det-tools" / name
        if own.is_file():
            return own
    return TEMPLATE_DIR / "00_system" / "det-tools" / name
