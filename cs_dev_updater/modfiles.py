"""Puts a built AIO folder into a mod folder and records what was put there.

The marker file identifies mods made by this plugin and lists the files that came
from the build. Only those files are removed by an update, so settings and other
files added to the mod survive it.
"""
from __future__ import annotations

import filecmp
import json
import os
import shutil
from collections.abc import Iterable
from pathlib import Path

MARKER = "cs_dev_updater.json"


def read_marker(mod_dir: Path) -> dict | None:
    """The marker's content, or None if this plugin did not make the mod.

    default: the mod was made with the default name, not one the user entered
    commit:  what is installed, or None if an install was interrupted
    build:   the build type, "release" or "dev"
    files:   the installed files, relative to the mod folder
    """
    try:
        data = json.loads((mod_dir / MARKER).read_text(encoding="utf-8"))
        return {"default": data["default"], "commit": data["commit"],
                "build": data.get("build", "release"), "files": list(data["files"])}
    except (FileNotFoundError, ValueError, KeyError, TypeError):
        return None


def _write_marker(mod_dir: Path, default: bool, commit: str | None, build: str,
                  files: list[str]) -> None:
    data = {"default": default, "commit": commit, "build": build, "files": files}
    temp = mod_dir / (MARKER + ".tmp")
    temp.write_text(json.dumps(data, indent=1), encoding="utf-8")
    os.replace(temp, mod_dir / MARKER)


def check_writable(files: Iterable[Path]) -> None:
    """Raises PermissionError if the game or a tool has one of the files open."""
    for file in files:
        if file.is_file():
            with open(file, "r+b"):
                pass


def install(aio: Path, mod_dir: Path, commit: str, build: str, default: bool) -> None:
    new = sorted(p.relative_to(aio).as_posix() for p in aio.rglob("*") if p.is_file())
    old = (read_marker(mod_dir) or {"files": []})["files"]

    new_keys = {f.lower() for f in new}
    root = mod_dir.resolve()
    stale = [f for f in old
             if f.lower() not in new_keys and (root / f).resolve().is_relative_to(root)]
    changed = [f for f in new
               if not (mod_dir / f).is_file() or not filecmp.cmp(aio / f, mod_dir / f)]

    # Before touching anything, so a mod in use is left as it was.
    check_writable(mod_dir / f for f in changed + stale)

    # No commit while files are in flux, so an interrupted install is redone.
    _write_marker(mod_dir, default, None, build, new + stale)
    for f in changed:
        (mod_dir / f).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(aio / f, mod_dir / f)
    for f in stale:
        (mod_dir / f).unlink(missing_ok=True)
        for parent in (mod_dir / f).parents:
            if parent == mod_dir or not parent.is_dir() or any(parent.iterdir()):
                break
            parent.rmdir()
    _write_marker(mod_dir, default, commit, build, new)
