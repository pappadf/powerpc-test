#!/usr/bin/env python3
"""Provenance hygiene: every in-tree vector file must name the pinned model.

This is the second half of CI item 4 (CI item 4, §7.5).  `make check-pin`
proves the *submodule* is clean and matches the recorded pointer; this proves
the *vectors* were generated from that same commit.  Without it, a submodule
bump that forgets to regenerate leaves vectors silently asserting the
behaviour of a model revision the repository no longer pins — the exact
confusion the provenance header exists to prevent.

Checks, per vector file under vectors/:

  * a `provenance` object is present                              (error)
  * `provenance.model.commit` == the recorded submodule pointer   (error)
  * `provenance.count` == len(vectors), when both are present     (error)
  * `provenance.tier` matches the tier directory the file sits in (error)
  * `provenance.instruction`, escaped per FORMAT.md §1.2 (a trailing `.`
    becomes `_dot`), matches the file stem                        (error)
  * `provenance.mem_window` equals the DECISIONS.md §5 default    (warning —
    regenerating with a different window is a supported escape hatch, §7.6)

Until M1.7 lands there are no vector files at all.  That is reported as
"nothing to check", explicitly labelled vacuous, and exits 0 — pass `--require
-vectors` (or set it in CI once vectors exist) to make emptiness an error.

Exit status: 0 clean, 1 violations found, 2 usage/environment error.
"""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
from pathlib import Path

# Keep the working tree clean: importing the helper below would
# otherwise drop a __pycache__ directory into .github/scripts/.
sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
from _vectorfiles import find_vector_files, load_vector_file  # noqa: E402

SUBMODULE = "powerpc-sail"
SHA_RE = re.compile(r"^[0-9a-f]{40}$")

# DECISIONS.md §5 / D7 — the default test memory window.
DEFAULT_MEM_WINDOW = {"base": "0x00100000", "size": "0x00010000"}


def recorded_pointer() -> str:
    """The submodule commit recorded in the repository, not the checkout's HEAD.

    Deliberately the recorded pointer: `make check-pin` already proves the
    checkout matches it, and reading the recorded value works even when the
    submodule has not been initialised.

    HEAD's tree first (what CI always sees); the index second, so the check
    still works before the submodule's first commit has been made.
    """
    for args, where in (
        (("ls-tree", "HEAD", SUBMODULE), "HEAD"),
        (("ls-files", "--stage", "--", SUBMODULE), "the index"),
    ):
        proc = subprocess.run(
            ("git", *args), capture_output=True, text=True, check=False
        )
        if proc.returncode != 0 or not proc.stdout.strip():
            continue
        fields = proc.stdout.split()
        # ls-tree:  <mode> commit <sha> <path>
        # ls-files: <mode> <sha> <stage> <path>
        if where == "HEAD":
            if len(fields) >= 3 and fields[1] == "commit":
                return fields[2]
        elif len(fields) >= 2 and fields[0] == "160000":
            sys.stderr.write(
                f"NOTE: {SUBMODULE} is not in HEAD yet; using the pointer "
                f"staged in the index\n"
            )
            return fields[1]
    sys.stderr.write(
        f"ERROR: cannot read the {SUBMODULE} submodule pointer from HEAD or "
        f"the index — is this a powerpc-test checkout with the submodule "
        f"registered?\n"
    )
    sys.exit(2)


def tier_of(path: Path, root: Path) -> str | None:
    try:
        rel = path.relative_to(root)
    except ValueError:
        return None
    return rel.parts[0] if len(rel.parts) > 1 else None


def stem_of(path: Path) -> str:
    name = path.name
    for suffix in (".json.gz", ".json"):
        if name.endswith(suffix):
            return name[: -len(suffix)]
    return name


def escaped(mnemonic: str) -> str:
    """The file-name form of a mnemonic (FORMAT.md §1.2).

    Every character outside `[a-z0-9]` is escaped; in the 601 set the only such
    character is a trailing `.`, written `_dot` — so `stwcx.` is stored as
    `stwcx_dot.json.gz`.
    """
    return mnemonic[:-1] + "_dot" if mnemonic.endswith(".") else mnemonic


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--vectors", default="vectors", type=Path)
    ap.add_argument(
        "--pin",
        default=None,
        help="expected model commit (default: the recorded submodule pointer)",
    )
    ap.add_argument(
        "--require-vectors",
        action="store_true",
        help="fail if no vector files exist (turn on once M1.7 has landed)",
    )
    args = ap.parse_args()

    pin = args.pin or recorded_pointer()
    if not SHA_RE.match(pin):
        sys.stderr.write(f"ERROR: expected pointer is not a 40-hex sha: {pin}\n")
        return 2

    files = find_vector_files(args.vectors)
    if not files:
        msg = (
            f"no vector files under {args.vectors}/ — provenance check is "
            f"VACUOUS (expected until M1.7 lands the bootstrap vectors)"
        )
        if args.require_vectors:
            print(f"ERROR: {msg.replace('is VACUOUS', 'has nothing to check')}")
            return 1
        print(f"NOTE: {msg}")
        return 0

    errors: list[str] = []
    warnings: list[str] = []

    for path in files:
        try:
            doc = load_vector_file(path)
        except ValueError as exc:
            errors.append(f"unreadable vector file: {exc}")
            continue

        if not isinstance(doc, dict) or "provenance" not in doc:
            errors.append(
                f"{path}: no `provenance` object — every released file must "
                f"carry one (the provenance rules in spec/FORMAT.md)"
            )
            continue
        prov = doc["provenance"]
        if not isinstance(prov, dict):
            errors.append(f"{path}: `provenance` is not an object")
            continue

        model = prov.get("model")
        commit = model.get("commit") if isinstance(model, dict) else None
        if not commit:
            errors.append(f"{path}: provenance.model.commit is missing")
        elif commit != pin:
            errors.append(
                f"{path}: provenance.model.commit {commit} != submodule "
                f"pointer {pin} — regenerate the tier, or bump the pointer back"
            )

        vectors = doc.get("vectors")
        count = prov.get("count")
        if isinstance(vectors, list) and isinstance(count, int):
            if count != len(vectors):
                errors.append(
                    f"{path}: provenance.count {count} != {len(vectors)} "
                    f"vectors actually present"
                )

        tier = tier_of(path, args.vectors)
        if tier and prov.get("tier") not in (None, tier):
            errors.append(
                f"{path}: provenance.tier {prov.get('tier')!r} does not match "
                f"its directory {tier!r}"
            )

        insn = prov.get("instruction")
        if insn is not None and escaped(insn) != stem_of(path):
            errors.append(
                f"{path}: provenance.instruction {insn!r} escapes to "
                f"{escaped(insn)!r}, which is not the file stem "
                f"{stem_of(path)!r} (FORMAT.md §1.2)"
            )

        window = prov.get("mem_window")
        if isinstance(window, dict):
            norm = {k: str(v).lower() for k, v in window.items() if k in ("base", "size")}
            expect = {k: v.lower() for k, v in DEFAULT_MEM_WINDOW.items()}
            if norm and norm != expect:
                warnings.append(
                    f"{path}: mem_window {window} differs from the "
                    f"DECISIONS.md §5 default {DEFAULT_MEM_WINDOW} — "
                    f"intentional regeneration, or a mistake?"
                )

    print(f"provenance: checked {len(files)} vector file(s) against pin {pin}")
    for w in warnings:
        print(f"WARNING: {w}")
    if errors:
        print()
        for e in errors:
            print(f"ERROR: {e}")
        return 1
    print("provenance: OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
