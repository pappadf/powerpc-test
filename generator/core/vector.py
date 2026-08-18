"""Build sparse test vectors from a probed step.

Turns (initial state, opcode, step result, derived read-set) into the JSON
object defined by spec/FORMAT.md, with the nesting conventions of
docs/DECISIONS.md §3.1.

The sparseness rules applied here are the whole point of the format:

* `initial` lists only what the outcome depends on -- the derived read-set --
  plus `cia` and `msr`, which every step consults (MSR gates IT/DT/FP/PR/EP)
  and which the per-vector shape in spec/FORMAT.md therefore requires always present.
* `final` lists only what the instruction wrote, minus anything the
  architecture leaves undefined; those go to `undefined` instead, because a
  runner must neither check them nor assume them unchanged (the three output categories in spec/RUNNING.md).
* Everything else is claimed unchanged, for all values -- the universally
  quantified claim of the sparseness contract in spec/FORMAT.md.
"""

from __future__ import annotations

import re
from typing import Iterable

from .harness import StepResult
from .state import MEM_ELEMENT_RE, State, format_value

_INDEXED = re.compile(r"^(gpr|fpr|cr|sprg|sr|batu|batl)(\d+)$")
_DOTTED = re.compile(r"^(xer|fpscr)\.(\w+)$")


def _nest(names: Iterable[str], value_of) -> dict:
    """Group flat element names into the format's nested JSON objects.

    gpr3 -> {"gpr": {"3": ...}};  xer.ca -> {"xer": {"ca": ...}};
    lr -> {"lr": ...}
    """
    out: dict = {}
    for name in sorted(names, key=_sort_key):
        m = _INDEXED.match(name)
        if m:
            group, idx = m.group(1), str(int(m.group(2)))
            out.setdefault(group, {})[idx] = format_value(name, value_of(name))
            continue
        m = _DOTTED.match(name)
        if m:
            group, fld = m.groups()
            out.setdefault(group, {})[fld] = format_value(name, value_of(name))
            continue
        if MEM_ELEMENT_RE.match(name):
            continue  # memory is emitted separately, as byte ranges
        if name == "reservation":
            # The one non-scalar element: a JSON object with a boolean, not a
            # hex string (spec/FORMAT.md §3). It has no `addr` key in v1
            # because the 601's stwcx. succeeds on the flag alone, so a
            # single-processor vector cannot observe the reserved address.
            out[name] = {"valid": bool(value_of(name))}
            continue
        out[name] = format_value(name, value_of(name))
    return out


def _sort_key(name: str):
    """Stable, human-friendly ordering: numeric indices sort numerically."""
    m = _INDEXED.match(name)
    if m:
        return (0, m.group(1), int(m.group(2)))
    m = _DOTTED.match(name)
    if m:
        return (1, m.group(1), m.group(2))
    return (2, name, 0)


def _mem_entries(state: State, ranges: list[tuple[int, int]]) -> list[dict]:
    """Byte-granular sparse memory entries for the given (addr, width) spans."""
    coalesced: list[tuple[int, int]] = []
    for addr, width in sorted(ranges):
        if coalesced and addr <= coalesced[-1][0] + coalesced[-1][1]:
            prev_addr, prev_w = coalesced[-1]
            end = max(prev_addr + prev_w, addr + width)
            coalesced[-1] = (prev_addr, end - prev_addr)
        else:
            coalesced.append((addr, width))
    return [
        {"addr": f"0x{a:08X}", "bytes": state.read_bytes(a, w).hex().upper()}
        for a, w in coalesced
    ]


def build_vector(
    name: str,
    opcode: int,
    asm: str,
    initial: State,
    result: StepResult,
    reads: set[str],
    writes: set[str] | None = None,
    undefined: Iterable[str] = (),
    timing: bool = False,
) -> dict:
    """Assemble one vector. `initial` must be the fully-specified input state.

    `writes` should be the *union* write-set from `readset.derive_write_set`,
    not `result.writes`: the harness sees writes by diffing state, so a write
    storing the value already present is invisible in any single run, and a
    vector that omitted it would tell the runner to expect that location
    unchanged.
    """
    writes = set(result.writes) if writes is None else set(writes)
    undefined = sorted(set(undefined))
    undefined_set = set(undefined)

    # Inputs: the derived read-set, always plus cia and msr.
    in_regs = {n for n in reads if not MEM_ELEMENT_RE.match(n)}
    in_regs |= {"cia", "msr"}
    in_regs.discard("nia")  # initial.nia is meaningless: step() does CIA = NIA
    # VX and FEX are derived from other FPSCR bits, not stored, so they are
    # never an *input*: a vector that pinned them could contradict the bits
    # they summarize once a runner randomizes those. The dependency is carried
    # by the summarized bits, which probing lists in their own right.
    in_regs -= {"fpscr.vx", "fpscr.fex"}
    initial_json = _nest(in_regs, lambda n: initial.regs.get(n, 0))

    # Input memory: exactly what the step read (exact, from the harness hooks),
    # excluding the instruction fetch -- the runner places the opcode itself
    # at cia (decision D1), so carrying those bytes here would duplicate it.
    reads_mem = [(a.addr, a.width) for a in result.data_accesses() if a.kind == "read"]
    initial_json["mem"] = _mem_entries(initial, reads_mem)

    # Outputs: what was written, minus architecturally-undefined locations.
    out_regs = {n for n in writes if n not in undefined_set}
    out_regs.add("nia")
    out_regs.discard("cia")  # final.cia is tautological (FORMAT.md)
    final_json = _nest(out_regs, lambda n: result.final.regs.get(n, 0))

    # Memory declared undefined must not also appear in `final.mem`. Stating a
    # value and stating that no value is defined are contradictory, and the
    # rule applies to byte ranges exactly as it does to registers -- `stfs`
    # storing a result the architecture leaves undefined writes real bytes,
    # but the vector must not assert them. Registers are filtered above via
    # `out_regs`; this is the same filter for memory, which was missing.
    undefined_ranges = []
    for element in undefined:          # not `name`: that is the vector's name
        m = MEM_ELEMENT_RE.match(element)
        if m:
            undefined_ranges.append((int(m.group(1), 16), int(m.group(2))))

    def _is_undefined(addr: int, width: int) -> bool:
        return any(addr < ua + uw and ua < addr + width
                   for ua, uw in undefined_ranges)

    writes_mem = [(a.addr, a.width) for a in result.mem_writes()
                  if not _is_undefined(a.addr, a.width)]
    if writes_mem:
        final_json["mem"] = _mem_entries(result.final, writes_mem)

    vector = {
        "name": name,
        "opcode": f"0x{opcode:08X}",
        "asm": asm,
        "initial": initial_json,
        "final": final_json,
        "reads": sorted(reads, key=_sort_key),
        "writes": sorted(writes, key=_sort_key),
        "undefined": undefined,
        "accesses": [
            {"kind": a.kind, "addr": f"0x{a.addr:08X}", "width": a.width}
            for a in sorted(result.data_accesses(), key=lambda a: (a.addr, a.kind))
        ],
        "exception": None,
        "flags": {"timing": timing},
    }

    if result.exception is not None:
        # An exception is an outcome, not a failure (the exceptions-are-outcomes rule in spec/FORMAT.md): the vector
        # asserts the vectored NIA, the saved state, and the MSR transform
        # exactly as it would assert any other output.
        vector["exception"] = {
            "vector": f"0x{result.exception:08X}",
            "srr0": format_value("srr0", result.final.regs.get("srr0", 0)),
            "srr1": format_value("srr1", result.final.regs.get("srr1", 0)),
            "dar": (
                format_value("dar", result.final.regs["dar"])
                if "dar" in writes
                else None
            ),
            "dsisr": (
                format_value("dsisr", result.final.regs["dsisr"])
                if "dsisr" in writes
                else None
            ),
            "msr_after": format_value("msr", result.final.regs.get("msr", 0)),
        }
    return vector
