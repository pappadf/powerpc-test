"""Coverage report for the encoding models.

Answers, from the extracted table alone (no emulator needed):

* how many of the model's instructions have an encoding model, and which do
  not;
* which PowerPC format classes are covered, and by how many instructions;
* per-instruction field counts, reserved-bit spans, and how many candidates
  the structured phases yield;
* how many candidates fall in each tier, so the ``model-choice/`` split
  (the invalid-form divergence in spec/FORMAT.md) is visible up front.

Usage::

    python3 -m generator.encodings.report              # summary
    python3 -m generator.encodings.report --per-insn   # one line per insn
    python3 -m generator.encodings.report --json       # machine readable

Import contract: this package shares its name with the Python standard
library's ``encodings`` package, which cannot be shadowed.  Import it only
as ``generator.encodings`` (repository root on ``sys.path``); run entry
points as ``python3 -m generator.encodings.<module>``.  See README.md.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter
from pathlib import Path

from . import generate as G
from .extract import INSTRUCTION_FILES, MODEL_DIR
from .table import load

FORMAT_ORDER = ["I", "B", "SC", "D", "X", "XL", "XFX", "XFL", "XO", "A", "M", "?"]


def model_constructors() -> set[str]:
    """Every ``union clause ast`` constructor the model declares.

    The instruction count the project quotes (187) counts AST constructors
    including the ``ILLEGAL`` decoder fallback; the number of *encodings* is
    larger, because several constructors carry a boolean that selects between
    two encodings (``fadd``/``fadds``, ``lfs``/``lfsu``, the eight
    multiply-adds).  Reporting both keeps the arithmetic honest.
    """
    ctors: set[str] = set()
    pat = re.compile(r"^union clause ast\s*=\s*([A-Za-z_][A-Za-z0-9_]*)", re.M)
    for rel in INSTRUCTION_FILES + ["ppc_insts_end.sail"]:
        path = MODEL_DIR / rel
        if path.exists():
            ctors |= set(pat.findall(path.read_text()))
    return ctors


def collect(seed=0, n: int | None = None) -> dict:
    tbl = load()
    ctors = model_constructors()
    modelled_ctors = {i.ctor for i in tbl}
    missing = sorted(ctors - modelled_ctors - {"ILLEGAL"})

    per_insn = []
    fmt_counts: Counter = Counter()
    kind_counts: Counter = Counter()
    total_norm = total_choice = 0
    for inst in tbl:
        norm = list(G.candidates(inst.mnemonic, seed=seed, n=n, table=tbl))
        choice = list(G.candidates(inst.mnemonic, seed=seed,
                                   tiers=(G.MODEL_CHOICE,), table=tbl))
        total_norm += len(norm)
        total_choice += len(choice)
        fmt_counts[inst.format] += 1
        for f in inst.fields:
            kind_counts[f.kind] += 1
        per_insn.append({
            "mnemonic": inst.mnemonic,
            "ctor": inst.ctor,
            "format": inst.format,
            "origin": inst.origin,
            "source": inst.source,
            "fields": len(inst.fields),
            "field_names": inst.field_names,
            "field_bits": sum(f.width for f in inst.fields),
            "reserved_spans": len(inst.reserved),
            "reserved_bits": sum(f["width"] for f in inst.reserved),
            "ra_or_zero": inst.ra_or_zero,
            "update_form": inst.update_form,
            "mask": f"0x{inst.mask:08X}",
            "match": f"0x{inst.match:08X}",
            "normative_candidates": len(norm),
            "model_choice_candidates": len(choice),
        })

    origins = Counter(i.origin for i in tbl)
    return {
        "model_commit": tbl.meta.get("model_commit"),
        "model_sources_dirty": tbl.meta.get("model_sources_dirty"),
        "ast_constructors_in_model": len(ctors),
        "ast_constructors_excluding_illegal": len(ctors - {"ILLEGAL"}),
        "encdec_clauses_in_model": tbl.meta.get("encdec_clauses"),
        "encodings_modelled": len(tbl),
        "constructors_modelled": len(modelled_ctors),
        "constructors_missing": missing,
        "origins": dict(origins),
        "formats": {f: fmt_counts.get(f, 0) for f in FORMAT_ORDER if fmt_counts.get(f)},
        "field_kinds": dict(sorted(kind_counts.items())),
        "total_fields": sum(p["fields"] for p in per_insn),
        "candidates": {
            "seed": str(seed),
            "n": n,
            "normative": total_norm,
            "model_choice": total_choice,
        },
        "sprs": {
            "readable": len(tbl.spr_readable),
            "writable": len(tbl.spr_writable),
        },
        "per_instruction": per_insn,
    }


def print_summary(data: dict, per_insn: bool, out=sys.stdout) -> None:
    p = lambda *a: print(*a, file=out)
    p("powerpc-test / generator/encodings — coverage report")
    p("=" * 62)
    commit = data["model_commit"] or "unknown"
    p(f"model commit                 {commit}"
      f"{'  (SOURCE FILES LOCALLY MODIFIED)' if data['model_sources_dirty'] else ''}")
    p("")
    p("Instruction coverage")
    p("-" * 62)
    p(f"  AST constructors in model                    "
      f"{data['ast_constructors_in_model']:>5}"
      f"   (incl. ILLEGAL fallback)")
    p(f"  ... real instructions                        "
      f"{data['ast_constructors_excluding_illegal']:>5}")
    p(f"  encdec clauses in model                      "
      f"{data['encdec_clauses_in_model']:>5}")
    p(f"  distinct encodings modelled here             "
      f"{data['encodings_modelled']:>5}")
    p(f"  constructors covered                         "
      f"{data['constructors_modelled']:>5}"
      f" / {data['ast_constructors_excluding_illegal']}")
    if data["constructors_missing"]:
        p(f"  NOT MODELLED: {', '.join(data['constructors_missing'])}")
    else:
        p("  not modelled                                     0")
    origins = ", ".join(f"{k}={v}" for k, v in sorted(data["origins"].items()))
    p(f"  provenance                                   {origins}")
    p("")
    p("Format classes")
    p("-" * 62)
    for fmt, count in data["formats"].items():
        p(f"  {fmt:<4} {count:>4}")
    p("")
    p("Operand fields")
    p("-" * 62)
    p(f"  total operand fields                         "
      f"{data['total_fields']:>5}")
    for kind, count in data["field_kinds"].items():
        p(f"    {kind:<8} {count:>4}")
    p("")
    p("SPR encodings (mfspr / mtspr operand domain)")
    p("-" * 62)
    p(f"  readable SPR numbers                         "
      f"{data['sprs']['readable']:>5}")
    p(f"  writable SPR numbers                         "
      f"{data['sprs']['writable']:>5}")
    p("")
    c = data["candidates"]
    p(f"Candidates (seed {c['seed']}, n={c['n']})")
    p("-" * 62)
    p(f"  normative                                    {c['normative']:>5}")
    p(f"  model-choice (invalid forms)                 {c['model_choice']:>5}")
    if per_insn:
        p("")
        p("Per instruction")
        p("-" * 62)
        p(f"  {'mnemonic':<12}{'form':<6}{'flds':>5}{'bits':>6}{'rsvd':>6}"
          f"{'norm':>7}{'choice':>8}  mask/match")
        for e in data["per_instruction"]:
            p(f"  {e['mnemonic']:<12}{e['format']:<6}{e['fields']:>5}"
              f"{e['field_bits']:>6}{e['reserved_bits']:>6}"
              f"{e['normative_candidates']:>7}{e['model_choice_candidates']:>8}"
              f"  {e['mask']}/{e['match']}")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--per-insn", action="store_true")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--seed", default=0)
    ap.add_argument("-n", type=int, default=None,
                    help="candidates per instruction (default: structured phases)")
    ap.add_argument("-o", "--out", type=Path)
    args = ap.parse_args(argv)

    data = collect(seed=args.seed, n=args.n)
    if args.json:
        text = json.dumps(data, indent=1) + "\n"
        if args.out:
            args.out.write_text(text)
        else:
            sys.stdout.write(text)
        return 0
    if args.out:
        with args.out.open("w") as fh:
            print_summary(data, args.per_insn, fh)
    else:
        print_summary(data, args.per_insn)
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
