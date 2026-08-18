#!/usr/bin/env python3
"""Readable semantic diff between two vector trees.

Used by the model-bump review (CI item 3, CI item 3), where the question is
"what did this model change do to the expected outputs?"  A raw `diff` cannot
answer it: released vector files are gzipped (binary to diff) and every
regeneration rewrites volatile provenance fields (timestamp, seed, generator
commit, model commit), which would bury the signal under noise.

So this tool decompresses, canonicalises (sorted keys, stable indent),
neutralises the volatile provenance fields — reporting them separately — and
emits a unified diff of what actually changed about the *claims* the vectors
make.

Usage:
    vector-diff.py <old-dir> <new-dir> [--exit-code]

Exit status: 0 no differences (or --exit-code not given), 1 differences found
with --exit-code, 2 usage error.
"""

from __future__ import annotations

import argparse
import difflib
import json
import sys
from pathlib import Path

# Keep the working tree clean: importing the helper below would
# otherwise drop a __pycache__ directory into .github/scripts/.
sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
from _vectorfiles import find_vector_files, load_vector_file  # noqa: E402

# Provenance fields that change on every regeneration by design (the provenance rules in spec/FORMAT.md).
# A difference here is expected and uninteresting; it is summarised, not diffed.
VOLATILE_PROVENANCE = ("generated", "seed", "count")
VOLATILE_NESTED = (("generator", "commit"), ("model", "commit"))


def canonicalise(doc: object) -> tuple[str, dict[str, str]]:
    """Return (stable text, the volatile provenance values that were removed)."""
    volatile: dict[str, str] = {}
    if isinstance(doc, dict) and isinstance(doc.get("provenance"), dict):
        prov = doc["provenance"]
        for key in VOLATILE_PROVENANCE:
            if key in prov:
                volatile[key] = str(prov[key])
                prov[key] = f"<{key}>"
        for outer, inner in VOLATILE_NESTED:
            sub = prov.get(outer)
            if isinstance(sub, dict) and inner in sub:
                volatile[f"{outer}.{inner}"] = str(sub[inner])
                sub[inner] = f"<{outer}.{inner}>"
    return json.dumps(doc, indent=2, sort_keys=True, ensure_ascii=False), volatile


def rel_map(root: Path) -> dict[str, Path]:
    return {str(p.relative_to(root)): p for p in find_vector_files(root)}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("old", type=Path)
    ap.add_argument("new", type=Path)
    ap.add_argument("--context", type=int, default=3)
    ap.add_argument(
        "--exit-code",
        action="store_true",
        help="exit 1 when the trees differ (for scripting)",
    )
    args = ap.parse_args()

    for d in (args.old, args.new):
        if not d.is_dir():
            sys.stderr.write(f"ERROR: not a directory: {d}\n")
            return 2

    old_files = rel_map(args.old)
    new_files = rel_map(args.new)

    differs = False
    removed = sorted(set(old_files) - set(new_files))
    added = sorted(set(new_files) - set(old_files))

    for name in removed:
        differs = True
        print(f"--- removed file: {name}")
    for name in added:
        differs = True
        print(f"+++ added file:   {name}")

    volatile_notes: list[str] = []
    for name in sorted(set(old_files) & set(new_files)):
        try:
            old_doc = load_vector_file(old_files[name])
            new_doc = load_vector_file(new_files[name])
        except ValueError as exc:
            differs = True
            print(f"!!! unreadable: {exc}")
            continue

        old_text, old_vol = canonicalise(old_doc)
        new_text, new_vol = canonicalise(new_doc)

        for key in sorted(set(old_vol) | set(new_vol)):
            o, n = old_vol.get(key, "-"), new_vol.get(key, "-")
            if o != n:
                volatile_notes.append(f"  {name}: provenance.{key}: {o} -> {n}")

        if old_text != new_text:
            differs = True
            for line in difflib.unified_diff(
                old_text.splitlines(keepends=True),
                new_text.splitlines(keepends=True),
                fromfile=f"a/{name}",
                tofile=f"b/{name}",
                n=args.context,
            ):
                sys.stdout.write(line)
            if not old_text.endswith("\n"):
                print()

    if volatile_notes:
        print()
        print("# provenance fields that change on every regeneration (expected):")
        for note in volatile_notes[:20]:
            print(f"# {note}")
        if len(volatile_notes) > 20:
            print(f"# ... and {len(volatile_notes) - 20} more")

    if not differs:
        print(
            f"# no semantic differences: {len(old_files)} file(s) compared, "
            f"identical apart from volatile provenance fields"
        )

    return 1 if (differs and args.exit_code) else 0


if __name__ == "__main__":
    sys.exit(main())
