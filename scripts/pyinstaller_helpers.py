"""Helpers used by VideoCaptioner.spec during PyInstaller analysis."""

from __future__ import annotations

from pathlib import Path
from typing import Any


def _dest_parts(dest: str) -> tuple[str, ...]:
    return Path(dest.replace("\\", "/")).parts


def drop_libs_dir_duplicates(analysis: Any) -> Any:
    """Remove redundant and unused binaries from an Analysis result.

    PyInstaller copies DLLs that ship in a package-local ``*.libs`` or
    ``*.dylibs`` directory to both that directory and the bundle root. The
    package registers its local directory with ``os.add_dll_directory`` before
    loading the extension, so the root copy is redundant. A root copy is only
    dropped when the same file name is present in a package-local directory.

    Pythonwin's ``win32ui.pyd`` is reachable only through the excluded IDE
    package, so its binaries are dropped as well.
    """
    local_names = set()
    for collection in (analysis.binaries, analysis.datas):
        for entry in collection:
            parts = _dest_parts(entry[0])
            if any(
                part.lower().endswith((".libs", ".dylibs")) for part in parts[:-1]
            ):
                local_names.add(parts[-1].lower())

    kept = []
    for dest, src, typecode in analysis.binaries:
        parts = _dest_parts(dest)
        if len(parts) == 1 and parts[0].lower() in local_names:
            continue
        if parts and parts[0].lower() == "pythonwin":
            continue
        kept.append((dest, src, typecode))
    analysis.binaries = kept
    return analysis
