#!/usr/bin/env python3
"""Size gate: keep release-scale vector tiers out of git history.

The repository layout in README.md is unambiguous — only `vectors/smoke/` is in-tree; the full tiers are
hundreds of megabytes and ship via GitHub Releases.  A large file that reaches
`main` cannot be removed without rewriting history, so this check is cheap
insurance that runs on every PR.

Two rules:

1. **Forbidden paths.**  Nothing may be tracked under a release-only tier
   directory (kept in sync with the repository `.gitignore`).
2. **Size ceiling.**  No tracked file may exceed --max-bytes (default 5 MiB).
   A warning threshold (--warn-bytes, default 1 MiB) flags files that are
   large enough to be worth a second thought but not yet fatal.

With `--base <ref>` only files added or modified relative to that ref are
size-checked (so an existing large file does not fail every future PR), but
the forbidden-path rule is always applied to the whole index.

Exit status: 0 clean, 1 violations found, 2 usage/environment error.
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys

# Release-only tiers: never committed (the repository layout in README.md, §8.5).  Mirrors the
# `vectors/*` block of /.gitignore — update both together.
FORBIDDEN_PREFIXES = (
    "vectors/full/",
    "vectors/mmu/",
    "vectors/model-choice/",
    "vectors/soak/",
)

DEFAULT_MAX_BYTES = 5 * 1024 * 1024
DEFAULT_WARN_BYTES = 1 * 1024 * 1024


def git(*args: str) -> str:
    proc = subprocess.run(
        ("git", *args), capture_output=True, text=True, check=False
    )
    if proc.returncode != 0:
        sys.stderr.write(f"git {' '.join(args)} failed:\n{proc.stderr}")
        sys.exit(2)
    return proc.stdout


def human(n: int) -> str:
    for unit in ("B", "KiB", "MiB", "GiB"):
        if n < 1024 or unit == "GiB":
            return f"{n:.1f} {unit}" if unit != "B" else f"{n} B"
        n /= 1024.0
    return f"{n} B"


def tracked_files() -> list[str]:
    return [p for p in git("ls-files", "-z").split("\0") if p]


def changed_files(base: str) -> list[str] | None:
    """Files added/modified between `base` and HEAD, or None if base is unusable."""
    probe = subprocess.run(
        ("git", "rev-parse", "--verify", "--quiet", base + "^{commit}"),
        capture_output=True,
        text=True,
        check=False,
    )
    if probe.returncode != 0:
        return None
    out = git("diff", "--name-only", "-z", "--diff-filter=AM", base, "HEAD")
    return [p for p in out.split("\0") if p]


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument(
        "--base",
        default=None,
        help="only size-check files added/modified relative to this ref",
    )
    ap.add_argument("--max-bytes", type=int, default=DEFAULT_MAX_BYTES)
    ap.add_argument("--warn-bytes", type=int, default=DEFAULT_WARN_BYTES)
    args = ap.parse_args()

    all_tracked = tracked_files()
    if not all_tracked:
        sys.stderr.write("ERROR: no tracked files — not a git checkout?\n")
        return 2

    errors: list[str] = []
    warnings: list[str] = []

    # Rule 1 — forbidden paths, always over the whole index.
    for path in all_tracked:
        for prefix in FORBIDDEN_PREFIXES:
            if path.startswith(prefix):
                errors.append(
                    f"{path}: lives under {prefix} — release-only tier, "
                    f"must never enter git history (the repository layout in README.md)"
                )

    # Rule 2 — size ceiling.
    scope_note = "all tracked files"
    scope = all_tracked
    if args.base:
        changed = changed_files(args.base)
        if changed is None:
            sys.stderr.write(
                f"NOTE: base ref '{args.base}' not resolvable; "
                f"size-checking all tracked files instead\n"
            )
        else:
            scope = changed
            scope_note = f"files added/modified vs {args.base} ({len(changed)})"

    for path in scope:
        try:
            size = os.path.getsize(path)
        except OSError:
            continue  # deleted in the worktree; nothing to weigh
        if size > args.max_bytes:
            errors.append(
                f"{path}: {human(size)} exceeds the "
                f"{human(args.max_bytes)} ceiling"
            )
        elif size > args.warn_bytes:
            warnings.append(f"{path}: {human(size)}")

    print(f"size gate: scanned {len(scope)} path(s) ({scope_note})")
    print(f"           forbidden prefixes: {', '.join(FORBIDDEN_PREFIXES)}")
    print(
        f"           ceiling {human(args.max_bytes)}, "
        f"warn at {human(args.warn_bytes)}"
    )

    for w in warnings:
        print(f"WARNING: large file: {w}")

    if errors:
        print()
        for e in errors:
            print(f"ERROR: {e}")
        print()
        print(
            "Full vector tiers ship as GitHub Release assets, never as commits.\n"
            "If a large file genuinely belongs in-tree, raise the ceiling in\n"
            ".github/scripts/check-large-files.py deliberately, in its own commit."
        )
        return 1

    print("size gate: OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
