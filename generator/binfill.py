"""Functional coverage bins: classify emitted vectors, report fill (M3.7).

The boundary-value rationale in generator/values/README.md's last bullet is the reason this exists. Branch coverage is
satisfied by one vector per arm, but the interesting behaviour often lives in
the *cross product* of things the model never branches on together -- rounding
mode against delivered result class against enabled exceptions, Rc/OE against
result sign against overflow. A suite can be at 100% branch coverage with
every one of those cells empty, so unfilled bins are treated like uncovered
branches: a reviewed work-list, not a pass.

This module classifies a generated vector onto the bin axes and asks the
registry which cells it lands in. **It classifies what can be determined from
the vector itself.** Where an axis needs information the vector does not carry
-- which FPR was the NaN "winner", how a delivered FP result should be
classified -- the group is reported as unclassified rather than guessed, and
`report()` says so. A bin wrongly marked filled is worse than one left empty:
it retires a coverage obligation nothing actually exercised.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from generator.values import bins as binlib  # noqa: E402

# Groups this module can classify from vector data alone. The rest need the
# model's internal FP result classification, which the wire protocol does not
# expose -- see `UNCLASSIFIED` and the note in report().
CLASSIFIABLE = {
    "int_rc_oe", "int_flags", "divide_outcomes", "shift_rotate",
    "mem_width_align", "exception_outcomes",
}
UNCLASSIFIED = {
    "fp_round_class_enable": "needs the delivered FP result class, which the "
                             "harness does not report",
    "fp_precision_path": "same, plus the single/double path taken",
    "fp_nan_propagation": "needs which operand the propagated NaN came from",
}

_PAGE = 0x1000

# Exception vector -> the `kind` axis of exception_outcomes. The program
# exception splits by its SRR1 cause bit, so it is resolved separately.
_EXC_KIND = {0x00000700: "program"}


def _sign(value: int) -> str:
    if value == 0:
        return "zero"
    return "negative" if value & 0x8000_0000 else "positive"


def _program_kind(srr1: int) -> str:
    """Split a program exception by its SRR1 cause bit (MPC601UM Table 5-15).

    Manual bits 11-14 -> sail bits 20-17: FP enabled, illegal, privileged,
    trap. Checked in the manual's priority order.
    """
    if srr1 >> 20 & 1:
        return "program_fp_enabled"
    if srr1 >> 19 & 1:
        return "program_illegal"
    if srr1 >> 18 & 1:
        return "program_privileged"
    if srr1 >> 17 & 1:
        return "program_trap"
    return "program_illegal"


def classify(mnemonic: str, fields: dict, initial, result) -> dict[str, dict]:
    """Axis values per bin group, for the groups that are determinable.

    Returns {group_name: {axis: value}}; a group absent from the result was
    not classifiable for this vector.
    """
    out: dict[str, dict] = {}
    rc = fields.get("rc", 0)
    oe = fields.get("oe", 0)

    # --- integer Rc/OE cross product ------------------------------------
    written_gprs = [n for n in result.writes if n.startswith("gpr")]
    if written_gprs and mnemonic not in ("lmw", "lswi", "lswx", "lscbx"):
        target = sorted(written_gprs)[0]
        out["int_rc_oe"] = {
            "rc": int(bool(rc)),
            "oe": int(bool(oe)),
            "result_sign": _sign(result.final.regs.get(target, 0)),
            "overflow": int(bool(result.final.regs.get("xer.ov", 0))),
        }

    # --- carry / overflow / summary-overflow interaction ------------------
    out["int_flags"] = {
        "ca_in": int(bool(initial.regs.get("xer.ca", 0))),
        "ca_out": int(bool(result.final.regs.get("xer.ca", 0))),
        "ov": int(bool(result.final.regs.get("xer.ov", 0))),
        "so_in": int(bool(initial.regs.get("xer.so", 0))),
    }

    # --- divides ----------------------------------------------------------
    if mnemonic in ("divw", "divwu", "div", "divs"):
        ra = initial.regs.get(f"gpr{fields.get('rA', 0)}", 0)
        rb = initial.regs.get(f"gpr{fields.get('rB', 0)}", 0)
        signed = mnemonic in ("divw", "div", "divs")
        a = ra - (1 << 32) if signed and ra & 0x8000_0000 else ra
        b = rb - (1 << 32) if signed and rb & 0x8000_0000 else rb
        if b == 0:
            outcome = "divide_by_zero"
        elif a % b == 0:
            outcome = "exact"
        else:
            outcome = ("truncated_negative" if (a < 0) != (b < 0)
                       else "truncated_positive")
        out["divide_outcomes"] = {"insn": mnemonic, "outcome": outcome,
                                  "oe": int(bool(oe))}

    # --- shifts and rotates ----------------------------------------------
    if mnemonic in ("slw", "srw", "sraw", "srawi"):
        if mnemonic == "srawi":
            n = fields.get("sh", 0)
        else:
            n = initial.regs.get(f"gpr{fields.get('rB', 0)}", 0) & 0x3F
        count = ("zero" if n == 0 else "thirtytwo" if n == 32
                 else "in_word" if n < 32 else "over_thirtytwo")
        out["shift_rotate"] = {
            "family": mnemonic,
            "count": count,
            "operand_sign": _sign(initial.regs.get(f"gpr{fields.get('rS', 0)}", 0)),
        }

    # --- memory width / alignment ----------------------------------------
    data = result.data_accesses()
    if data:
        acc = data[0]
        if acc.addr % acc.width == 0:
            alignment = "aligned"
        elif acc.addr // _PAGE != (acc.addr + acc.width - 1) // _PAGE:
            alignment = "crosses_page"
        else:
            alignment = "misaligned_in_page"
        out["mem_width_align"] = {
            "width": acc.width,
            "alignment": alignment,
            # HID0[LM] selects little-endian on the 601; core vectors hold it 0.
            "endian": "little" if initial.regs.get("hid0", 0) >> 3 & 1 else "big",
            "direction": "store" if any(x.kind == "write" for x in data) else "load",
        }

    # --- exception outcomes ----------------------------------------------
    if result.exception is not None:
        kind = _EXC_KIND.get(result.exception)
        if kind == "program":
            kind = _program_kind(result.final.regs.get("srr1", 0))
        if kind:
            msr = initial.regs.get("msr", 0)
            out["exception_outcomes"] = {
                "kind": kind,
                "pr": msr >> 14 & 1,
                "ep": msr >> 6 & 1,
            }
    return out


class BinTracker:
    """Accumulates bin fill across a generation run."""

    def __init__(self, registry=None):
        self.registry = registry or binlib.default_registry()
        self.classified = 0
        self.excluded = 0
        self.unmatched: list[str] = []
        self._groups = {g.name: g for g in binlib.GROUPS}

    def observe(self, vector_id: str, mnemonic: str, fields: dict,
                initial, result) -> None:
        for group, axes in classify(mnemonic, fields, initial, result).items():
            ids = self.registry.match(group, **axes)
            if not ids:
                # Two very different reasons a classification can match no bin,
                # and conflating them hides the one that matters. A cell the
                # group deliberately excludes is working as designed -- e.g.
                # int_rc_oe drops overflow=1 with Rc=0 and OE=0, because with
                # neither CR0 nor OV written nothing can observe it. A cell
                # that is *not* excluded and still matches nothing means the
                # classifier and the bin definition disagree about an axis
                # vocabulary, and one of the two is wrong.
                g = self._groups.get(group)
                if g is not None and g.exclude is not None and g.exclude(dict(axes)):
                    self.excluded += 1
                else:
                    self.unmatched.append(f"{group}: {axes}")
                continue
            for bin_id in ids:
                self.registry.mark_filled(bin_id, vector_id)
            self.classified += 1

    def report(self) -> str:
        lines = ["# Functional coverage bins", "",
                 "Generated by `generator/binfill.py`. Unfilled bins are a "
                 "work-list, not a failure (the boundary-value rationale in generator/values/README.md).", ""]
        total = len(self.registry.bins())
        filled = len(self.registry.filled())
        lines += [f"- bins defined: **{total}**",
                  f"- filled: **{filled}** ({100.0 * filled / total:.1f}%)",
                  f"- classifications made: {self.classified}",
                  f"- classifications landing in a deliberately excluded cell: "
                  f"{self.excluded}", ""]

        lines += ["| group | filled | of | classifiable |", "|---|---|---|---|"]
        for group, n in sorted(binlib.summary().items()):
            if group == "TOTAL":
                continue
            got = len(self.registry.filled(group))
            note = "yes" if group in CLASSIFIABLE else "**no** — see below"
            lines.append(f"| `{group}` | {got} | {n} | {note} |")

        if UNCLASSIFIED:
            lines += ["", "## Groups this generator cannot yet classify", "",
                      "Reported as unfilled rather than guessed: a bin wrongly "
                      "marked filled retires a coverage obligation that nothing "
                      "exercised.", ""]
            for group, why in sorted(UNCLASSIFIED.items()):
                lines.append(f"- `{group}` — {why}")

        if self.unmatched:
            lines += ["", "## Classifications that matched no bin", "",
                      "The classifier and the bin definitions disagree about an "
                      "axis vocabulary here; one of the two is wrong.", ""]
            for item in sorted(set(self.unmatched))[:20]:
                lines.append(f"- `{item}`")
        return "\n".join(lines) + "\n"
