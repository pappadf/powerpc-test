"""Cross-validate the extracted encoding models against the real decoder.

The extracted table is a *claim* about what the model's ``encdec`` mapping
does.  This module tests the claim against the model itself: it feeds each
generated opcode to the built emulator, which fetches it, runs it through
``encdec``, and prints the ``assembly`` mapping's spelling on its ``-v 0x1``
trace line.  If the emulator names a different instruction, or spells the
operands differently, the encoding model is wrong — and catching that before
a million vectors are generated from it is the entire point.

The check is exact and two-sided:

* a **normative** candidate must disassemble to the string this module's
  renderer produced (same mnemonic, same operands, same formatting);
* an **invalid-form** candidate that drives reserved bits to 1 must
  disassemble to ``.long 0x...`` — i.e. the model *does* refuse it, which is
  the the invalid-form divergence in spec/FORMAT.md divergence, observed rather than assumed.

Usage (from the repository root)::

    python3 -m generator.encodings.validate                 # sample every insn
    python3 -m generator.encodings.validate -n 100          # deeper sample
    python3 -m generator.encodings.validate add lwzu bc     # named instructions

Requires the emulator: ``make -C powerpc-sail emulator`` (with Sail on PATH).
The submodule is never modified.

Import contract: this package shares its name with the Python standard
library's ``encodings`` package, which cannot be shadowed.  Import it only
as ``generator.encodings`` (repository root on ``sys.path``); run entry
points as ``python3 -m generator.encodings.<module>``.  See README.md.
"""

from __future__ import annotations

import argparse
import concurrent.futures
import os
import re
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

from . import generate as G
from .table import load

REPO_ROOT = Path(__file__).resolve().parents[2]

#: The core whose emulator is used when none is named. Each core decodes a
#: different instruction set, so validating a table against the wrong one
#: would report every core-specific encoding as illegal.
DEFAULT_CORE = "p601"


def emulator_path(core: str = DEFAULT_CORE) -> Path:
    """Where the submodule leaves one core's emulator."""
    return REPO_ROOT / "powerpc-sail" / "build" / f"ppc_{core}"


EMULATOR = emulator_path()

#: The address candidate opcodes are placed at.  Any address works in real
#: mode; this one matches the model's own smoke test.
LOAD_ADDR = 0x1000

_TRACE_RE = re.compile(
    r"^\[trace\]\s+0x([0-9A-Fa-f]{8})\s+0x([0-9A-Fa-f]{8})\s+(.*)$"
)


@dataclass
class Result:
    mnemonic: str
    opcode: int
    expected: str
    actual: str | None

    @property
    def ok(self) -> bool:
        return self.actual is not None and self.actual == self.expected

    def describe(self) -> str:
        return (f"{self.mnemonic:<10} 0x{self.opcode:08X} "
                f"expected {self.expected!r} got {self.actual!r}")


def disassemble_one(opcode: int, emulator: Path = EMULATOR) -> str | None:
    """Ask the emulator what *opcode* decodes to.

    Runs exactly one instruction, so nothing the instruction does to the
    machine can affect the answer: the trace line is printed after ``encdec``
    and before ``execute``.
    """
    fd, path = tempfile.mkstemp(suffix=".bin")
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(opcode.to_bytes(4, "big"))
        proc = subprocess.run(
            [str(emulator), "-b", f"{LOAD_ADDR:#x},{path}", "-n", f"{LOAD_ADDR:#x}",
             "-l", "1", "-v", "0x1"],
            capture_output=True, text=True,
        )
    finally:
        os.unlink(path)
    for line in proc.stdout.splitlines():
        m = _TRACE_RE.match(line)
        if m and int(m.group(1), 16) == LOAD_ADDR:
            if int(m.group(2), 16) != opcode:  # pragma: no cover - sanity
                return None
            return m.group(3).strip()
    return None


def check(candidates, emulator: Path = EMULATOR, jobs: int = 8) -> list[Result]:
    """Disassemble every candidate and compare with its expected spelling."""
    cands = list(candidates)
    with concurrent.futures.ThreadPoolExecutor(max_workers=jobs) as pool:
        actuals = list(pool.map(
            lambda c: disassemble_one(c.opcode, emulator), cands))
    return [Result(c.mnemonic, c.opcode, c.asm, a) for c, a in zip(cands, actuals)]


def sample(mnemonics, seed=0, n: int = 24, invalid: bool = True):
    """The candidate stream this module validates: normative plus invalid."""
    tbl = load()
    for m in mnemonics:
        yield from G.candidates(m, seed=seed, n=n, table=tbl)
        if invalid:
            yield from G.candidates(
                m, seed=seed, tiers=(G.MODEL_CHOICE,), table=tbl)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("mnemonics", nargs="*", help="default: all of them")
    ap.add_argument("-n", type=int, default=24,
                    help="normative candidates per instruction (default 24)")
    ap.add_argument("--seed", default=0)
    ap.add_argument("--no-invalid", action="store_true",
                    help="skip the invalid-form candidates")
    ap.add_argument("-j", "--jobs", type=int, default=8)
    ap.add_argument("--emulator", type=Path, default=EMULATOR)
    ap.add_argument("--max-report", type=int, default=40)
    args = ap.parse_args(argv)

    if not args.emulator.exists():
        print(f"emulator not built: {args.emulator}\n"
              f"  export PATH=/opt/sail/bin:$PATH && make -C powerpc-sail emulator",
              file=sys.stderr)
        return 2

    tbl = load()
    names = args.mnemonics or tbl.mnemonics()
    for name in names:
        if name not in tbl:
            print(f"no encoding model for {name!r}", file=sys.stderr)
            return 2

    cands = list(sample(names, seed=args.seed, n=args.n,
                        invalid=not args.no_invalid))
    print(f"validating {len(cands)} candidate opcodes across {len(names)} "
          f"instructions against {args.emulator}")
    results = check(cands, args.emulator, args.jobs)

    bad = [r for r in results if not r.ok]
    by_insn: dict[str, int] = {}
    for r in bad:
        by_insn[r.mnemonic] = by_insn.get(r.mnemonic, 0) + 1

    print(f"  matched   {len(results) - len(bad)}/{len(results)}")
    if bad:
        print(f"  MISMATCHED {len(bad)} across {len(by_insn)} instructions:")
        for r in bad[:args.max_report]:
            print(f"    {r.describe()}")
        if len(bad) > args.max_report:
            print(f"    ... and {len(bad) - args.max_report} more")
        return 1
    print("  every generated opcode decodes to the instruction it was built for")
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
