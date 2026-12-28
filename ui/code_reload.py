"""Pick up new code after a push without a reboot.

Streamlit re-reads each page file on every run but keeps modules it already imported (core/, ui/, ...) in memory.
On Streamlit Community Cloud a push updates the files while the server keeps running, so a new page could call an
old module ("module 'core.ranking' has no attribute ..."). Each run, this checks the project's loaded modules
against their files; if any file changed since it was loaded, every project module is dropped so the run imports
the new code, and Streamlit's caches are cleared. streamlit_app.py imports this module fresh on every run.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PACKAGES = ("core", "ui", "providers", "scanner", "app_pages")
_STAMPS = "_earnings_evaluator_code_stamps"     # kept on `sys` so it lives as long as the server process


def _project_modules() -> dict[str, str]:
    out = {}
    for name, mod in list(sys.modules.items()):
        if name.split(".")[0] not in PACKAGES or name == __name__:
            continue
        f = getattr(mod, "__file__", None)
        if f and Path(f).resolve().is_relative_to(ROOT):
            out[name] = f
    return out


def _mtime(f: str) -> float | None:
    try:
        return os.path.getmtime(f)
    except OSError:
        return None


def _stamps() -> dict[str, float | None]:
    stamps = getattr(sys, _STAMPS, None)
    if stamps is None:
        stamps = {}
        setattr(sys, _STAMPS, stamps)
    return stamps


def refresh() -> list[str]:
    """At the start of a run: drop every project module if any loaded one changed on disk since it was stamped.
    Returns the changed module names."""
    stamps = _stamps()
    mods = _project_modules()
    changed = [n for n, f in mods.items() if n in stamps and _mtime(f) != stamps[n]]
    if changed:
        for n in mods:
            sys.modules.pop(n, None)
        stamps.clear()
        try:
            import streamlit as st
            st.cache_data.clear()
            st.cache_resource.clear()
        except Exception:
            pass
    return changed


def stamp() -> None:
    """At the end of a run (even a failed one): record the file time of every project module loaded so far, so a
    module is stamped in the same run that imported it."""
    stamps = _stamps()
    for n, f in _project_modules().items():
        stamps.setdefault(n, _mtime(f))
