"""Shared helpers for the CI scripts: finding and loading vector files.

Vector files are per-mnemonic JSON, gzipped in released tiers (the file-organization rules in spec/FORMAT.md).
In-tree hand-written bootstrap vectors (M1.7) may be plain `.json` so they
diff readably, so both extensions are accepted everywhere.
"""

from __future__ import annotations

import gzip
import json
from pathlib import Path

VECTOR_SUFFIXES = (".json", ".json.gz")

# Files under vectors/ that are not vector files.
_EXCLUDED_NAMES = {"README.md"}


def find_vector_files(root: Path) -> list[Path]:
    """Every vector file under `root`, sorted, deterministic."""
    if not root.is_dir():
        return []
    found = [
        p
        for p in root.rglob("*")
        if p.is_file()
        and p.name not in _EXCLUDED_NAMES
        and (p.name.endswith(".json") or p.name.endswith(".json.gz"))
    ]
    return sorted(found)


def load_vector_file(path: Path):
    """Parse a vector file, transparently handling gzip.

    Raises ValueError with the path attached on malformed input, so callers
    can report which file is broken without a traceback.
    """
    try:
        if path.name.endswith(".gz"):
            with gzip.open(path, "rt", encoding="utf-8") as fh:
                return json.load(fh)
        with path.open("r", encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, json.JSONDecodeError, gzip.BadGzipFile) as exc:
        raise ValueError(f"{path}: {exc}") from exc
