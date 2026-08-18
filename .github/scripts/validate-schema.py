#!/usr/bin/env python3
"""Validate spec/vector.schema.json, and every vector file against it.

This is the fast lint that needs no Sail toolchain and no built emulator, so
it runs on every push and PR.  It does three levels of checking and *reports
which levels it actually performed* — a check that quietly degrades to
nothing is worse than no check at all:

  L1  the schema file parses as JSON and has the structural keys a JSON
      Schema document needs                     (always performed)
  L2  the schema is itself a valid JSON Schema, per the `jsonschema`
      library's meta-validator                  (needs `pip install jsonschema`)
  L3  every vector file under vectors/ validates against the schema
      (needs L2, and needs vector files to exist — until M1.7 lands there
      are none, and that is reported as vacuous rather than as success)

Exit status: 0 clean, 1 validation failure, 2 usage/environment error.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

# Keep the working tree clean: importing the helper below would
# otherwise drop a __pycache__ directory into .github/scripts/.
sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
from _vectorfiles import find_vector_files, load_vector_file  # noqa: E402

REQUIRED_SCHEMA_KEYS = ("$schema", "$id", "type")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--schema", default="spec/vector.schema.json", type=Path)
    ap.add_argument("--vectors", default="vectors", type=Path)
    ap.add_argument(
        "--require-vectors",
        action="store_true",
        help="fail if no vector files are found (use once M1.7 has landed)",
    )
    args = ap.parse_args()

    levels: list[str] = []
    failures: list[str] = []

    # --- L1: the schema file parses ----------------------------------------
    if not args.schema.is_file():
        sys.stderr.write(f"ERROR: schema not found: {args.schema}\n")
        return 2
    try:
        with args.schema.open("r", encoding="utf-8") as fh:
            schema = json.load(fh)
    except json.JSONDecodeError as exc:
        print(f"ERROR: {args.schema} is not valid JSON: {exc}")
        return 1
    if not isinstance(schema, dict):
        print(f"ERROR: {args.schema} must be a JSON object at the top level")
        return 1
    missing = [k for k in REQUIRED_SCHEMA_KEYS if k not in schema]
    if missing:
        failures.append(
            f"{args.schema}: missing top-level key(s): {', '.join(missing)}"
        )
    levels.append("L1 JSON well-formedness + structural keys")

    # --- L2: the schema is a valid schema ----------------------------------
    validator_cls = None
    try:
        import jsonschema  # type: ignore
    except ImportError:
        print(
            "NOTE: the `jsonschema` package is not installed — "
            "L2 (meta-validation) and L3 (vector validation) were SKIPPED.\n"
            "      Install it (`pip install jsonschema`) for the full check; "
            "CI always installs it."
        )
    else:
        validator_cls = jsonschema.validators.validator_for(schema)
        try:
            validator_cls.check_schema(schema)
            levels.append(f"L2 meta-validation ({validator_cls.__name__})")
        except jsonschema.exceptions.SchemaError as exc:
            failures.append(f"{args.schema} is not a valid JSON Schema: {exc}")
            validator_cls = None

    # --- L3: vector files validate against the schema ----------------------
    vector_files = find_vector_files(args.vectors)
    if validator_cls is not None:
        if not vector_files:
            msg = (
                f"no vector files found under {args.vectors}/ — "
                f"L3 is VACUOUS (expected until M1.7 lands the hand-written "
                f"bootstrap vectors)"
            )
            if args.require_vectors:
                failures.append(msg.replace("is VACUOUS", "cannot run"))
            else:
                print(f"NOTE: {msg}")
        else:
            validator = validator_cls(schema)
            for path in vector_files:
                try:
                    doc = load_vector_file(path)
                except ValueError as exc:
                    failures.append(f"unreadable vector file: {exc}")
                    continue
                errors = sorted(
                    validator.iter_errors(doc), key=lambda e: list(e.path)
                )
                for err in errors[:5]:
                    loc = "/".join(str(p) for p in err.absolute_path) or "<root>"
                    failures.append(f"{path}: at {loc}: {err.message}")
                if len(errors) > 5:
                    failures.append(
                        f"{path}: ... and {len(errors) - 5} further "
                        f"schema violation(s)"
                    )
            levels.append(f"L3 validated {len(vector_files)} vector file(s)")

    print("schema validation performed: " + "; ".join(levels))
    if failures:
        print()
        for f in failures:
            print(f"ERROR: {f}")
        return 1
    print("schema validation: OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
