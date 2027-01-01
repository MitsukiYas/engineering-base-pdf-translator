#!/usr/bin/env python3
"""Create (or complete) an Engineering Base vault that this skill can write to.

Creates the 01_-08_ domain folders, raw/ and raw-work/, copies 00_system/ (tools,
templates, rules) from the bundled vault-template/, and builds the hub files.
Files that already exist are never overwritten, and a folder that already holds
other content is refused unless it is an Engineering Base vault.

Usage:
    python init_vault.py <vault_dir> [--set-default]
"""

from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
from pathlib import Path

from vault_paths import LOCAL_DEFAULT, ROOT_HUB, TEMPLATE_DIR, find_tool

DOMAINS = {
    "01_mechanical": ("theory", "manuals", "norms", "commercial-parts"),
    "02_electrical-and-pcb": ("theory", "manuals", "norms", "components"),
    "03_control-and-dynamics": ("theory", "manuals", "norms"),
    "04_embedded-and-interfaces": ("theory", "manuals", "norms"),
    "05_cv-and-ml": ("theory", "manuals", "norms"),
    "06_research-and-literature": ("papers",),
    "07_lessons-learned": (),
    "08_system-integration": (),
}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("vault", help="Vault folder to create or complete.")
    ap.add_argument("--set-default", action="store_true", help="Remember this vault as the skill's default on this machine.")
    args = ap.parse_args()

    vault = Path(args.vault).expanduser().resolve()
    if vault.is_file():
        print(f"ERROR: not a folder: {vault}", file=sys.stderr)
        return 1
    # build_index.py deletes legacy index.md files, so never run it on an unrelated folder.
    if vault.is_dir() and not (vault / ROOT_HUB).is_file():
        if any(p.name != ".obsidian" for p in vault.iterdir()):
            print(f"ERROR: folder is not empty and is not an Engineering Base vault: {vault}", file=sys.stderr)
            return 1

    for domain, subfolders in DOMAINS.items():
        for folder in (vault / domain, vault / "raw" / domain, *(vault / domain / s for s in subfolders)):
            folder.mkdir(parents=True, exist_ok=True)
    (vault / "raw-work").mkdir(exist_ok=True)

    copied = kept = 0
    for src in sorted(TEMPLATE_DIR.rglob("*")):
        if not src.is_file() or "__pycache__" in src.parts:
            continue
        dst = vault / src.relative_to(TEMPLATE_DIR)
        if dst.exists():
            kept += 1
            continue
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src, dst)
        copied += 1
    print(f"Vault ready: {vault} ({copied} system file(s) copied, {kept} existing kept)", flush=True)

    code = subprocess.run([sys.executable, str(find_tool("build_index.py", vault)), "--vault", str(vault)]).returncode
    if code == 0 and args.set_default:
        LOCAL_DEFAULT.write_text(str(vault) + "\n", encoding="utf-8")
        print(f"Default vault saved -> {LOCAL_DEFAULT}")
    return code


if __name__ == "__main__":
    sys.exit(main())
