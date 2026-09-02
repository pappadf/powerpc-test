#!/usr/bin/env python3
"""Generation pipeline driver (the generation-pipeline design in generator/README.md, milestone M3.5).

Turns the encoding models and value libraries into verified sparse vectors:

    candidate opcode + candidate state
        -> one step in the model (harness)
        -> exact write-set and memory footprint
        -> probed register read-set
        -> self-fuzz verification of the sparseness claim
        -> sparse vector
        -> provenance-stamped file

A candidate is dropped -- loudly, with a counted reason -- rather than emitted
whenever anything about it is not trustworthy: an address outside the test
memory window, an invalid form the model traps on, or a self-fuzz failure.
Silence about a dropped candidate would be indistinguishable from coverage.

Usage:
    python3 generator/generate.py --instruction add --count 20 \
        --out vectors/smoke --seed 1
    python3 generator/generate.py --list
"""

from __future__ import annotations

import argparse
import random
import sys
from collections import Counter
from pathlib import Path

# Import through the `generator.` package prefix, never bare. `encodings` is a
# standard-library package name that CPython imports during interpreter
# startup, so a bare `import encodings` always resolves to the stdlib one no
# matter what sys.path says -- putting generator/ on sys.path would silently
# get the wrong module.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from generator.core import emit, vector  # noqa: E402
from generator.core.harness import (  # noqa: E402
    FootprintOverflow, Harness, HarnessError, harness_path, probe_core,
)
from generator.core.readset import analyze  # noqa: E402
from generator.core import state as state_mod  # noqa: E402
from generator.core.state import (  # noqa: E402
    WINDOW_BASE, State, derive_fpscr_summary, fill_window, in_window,
    is_element, select_core,
)
from generator import binfill  # noqa: E402
from generator.encodings import table  # noqa: E402
from generator.encodings.extract import CORES, DEFAULT_CORE, table_path  # noqa: E402
from generator.encodings.table import spr_number  # noqa: E402
from generator.encodings.generate import (  # noqa: E402
    TBR_NUMBERS, spr_field as enc_spr_field,
)
from generator.undefined import entries as undefined_map  # noqa: E402
from generator.values import fp as fpvals  # noqa: E402
from generator.values import integers as intvals  # noqa: E402

# Instruction bytes live at the bottom of the window; data operands are placed
# clear of them so a store cannot overwrite the instruction under test.
CIA = WINDOW_BASE
DATA_BASE = WINDOW_BASE + 0x1000
DATA_SPAN = 0x8000

# How much of the window to fill with data. The *window* stays 64 KiB -- that
# is the format's declared `mem_window` and does not change -- but only the
# part operands can reach needs distinguishable bytes in it, and the fill is
# re-sent to the harness on every step as one enormous MEM line. Operands live
# in DATA_BASE..DATA_BASE+DATA_SPAN with displacements under 256, so 40 KiB
# covers everything reachable with room to spare, and filling the other 24 KiB
# cost 1.5x the whole step rate for nothing (measured: 117 -> 180 steps/sec).
FILL_SIZE = 0xA000

# Real mode, supervisor, FP available: MSR[FP]=1 (bit 13), MSR[ME]=1 (bit 12).
# IT/DT stay 0 -- core vectors run with translation off (the translation-off rule for core vectors in spec/RUNNING.md) -- and
# EP stays 0 so exception vectors are the low ones a hardware runner can
# actually install handlers for (the test-memory-window rules in spec/FORMAT.md).
MSR_CORE = 0x0000_3000

# Integer corners come from generator/values/, not a hand-written list here:
# that library states, per value, which bug class it exists to catch, and it is
# tested. Duplicating a smaller version of it in the driver was how the corners
# that matter most -- the carry-across-bit-31 triples, the sign boundaries --
# went unexercised (the boundary-value rationale in generator/values/README.md: branch coverage is blind to data corners).
_INT_CORNERS = sorted({
    v
    for group in (intvals.EXTREMES, intvals.SIGN_BOUNDARY,
                  intvals.BYTE_PATTERNS, intvals.WALKING_ONES)
    for v in group
})

# Double-precision operands from the TestFloat case sequences, plus the
# directed hard cases (ties-to-even, double rounding, denormal boundaries).
# Floating point is both the most valuable thing to generate vectors for and
# the most likely home of model bugs (the 601 scope in docs/DECISIONS.md), and random 64-bit patterns
# are almost never interesting floats.
def _fp_pool(limit: int = 512) -> list[int]:
    # A hard case is a whole operand *tuple* for one operation; flatten it,
    # since this pool seeds individual FPRs rather than driving a specific op.
    pool: list[int] = [bits for c in fpvals.HARD_CASES for bits in c.operands]
    for i, bits in enumerate(fpvals.cases_a(fpvals.F64)):
        if i >= limit:
            break
        pool.append(bits)
    return pool or [0]


_FP_CORNERS = _fp_pool()


# Inputs that certain instructions always consult, but that probing cannot
# reliably see, because whether they change the outcome depends on the data.
#
# `lscbx` reads bytes until one equals XER[CMPB] or the XER[BC] count runs out.
# With ~22 bytes of random memory a random compare byte matches about 9% of the
# time, so six probe trials miss the dependency more often than they find it,
# and self-fuzz's eight trials let roughly half of those through. The result
# was a vector that omitted `xer.cmpb`, passed generation, and then failed a
# correct implementation whenever the runner's randomization happened to pick a
# matching byte -- the exact nondeterministic failure the sparse design exists
# to prevent.
#
# Listing them unconditionally is a safe over-approximation (the sparseness contract in spec/FORMAT.md) and
# far cheaper than making probing data-aware. Keyed by base mnemonic; the
# string instructions share the XER[BC] dependency.
READ_SET_FLOOR = {
    "lscbx": {"xer.bc", "xer.cmpb"},
    "lswx": {"xer.bc"},
    "stswx": {"xer.bc"},
}


def _gpr_pool(rng: random.Random) -> int:
    if rng.random() < 0.5:
        # Window-relative, 8-byte aligned, well inside the data area.
        return DATA_BASE + (rng.randrange(0, DATA_SPAN // 8) * 8)
    return rng.choice(_INT_CORNERS)


# Operand fields that are *sources*. `rD`/`frD`/`crbD`/`crfD` is the
# destination in every form that has one; a store's source is spelled
# `rS`/`frS`, and `crfS`/`crbA`/`crbB` are the CR sources.
_SOURCE_FIELDS = ("rA", "rB", "rS", "frA", "frB", "frC", "frS",
                  "crbA", "crbB", "crfS", "crfs", "bi")


def source_registers(inst, fields: dict) -> set[str]:
    """Registers the encoding names as inputs -- always part of the read-set.

    Probing samples, and a dependency that is only visible for a small
    fraction of inputs is one it will usually miss. `divwu rD,rA,rB` is the
    clean example: when the divisor is large the quotient is 0 for almost every
    dividend, so perturbing the dividend changes nothing observable, probing
    concludes it is not read, and the vector then fails whenever a runner's
    randomization happens to pick a dividend that is large enough. That is the
    same class of bug as `lscbx` reading XER[CMPB], and sampling harder does
    not fix a class.

    The encoding already knows the answer, so take it from there: a register
    the instruction names as a source is read, whether or not perturbing it
    happened to show. Over-approximating the read-set is always safe -- a
    listed input that did not matter only makes the vector slightly larger.

    `rA` is excluded for the "rA or 0" forms when it is r0, because there the
    encoding means the literal zero rather than GPR0.
    """
    out: set[str] = set()
    for f in inst.fields:
        if f.name not in _SOURCE_FIELDS or f.name not in fields:
            continue
        n = fields[f.name]
        if f.name == "rA" and n == 0 and "rA" in inst.ra_or_zero:
            continue
        if f.kind == "gpr":
            out.add(f"gpr{n}")
        elif f.kind == "fpr":
            out.add(f"fpr{n}")
        elif f.kind in ("crbit", "bi"):
            # A CR *bit* index; the vocabulary's granularity is the 4-bit
            # field that contains it. The CR-logical family reads two such
            # bits and writes a third, and probing missed the sources for
            # exactly the same reason it missed `divwu`'s dividend.
            out.add(f"cr{n // 4}")
        elif f.kind == "crf":
            out.add(f"cr{n}")
    return out


# Instructions that compute a data effective address the step result can
# fail to show. The window check below inspects the accesses the model
# PERFORMED, and these are exactly the forms that can compute an EA and then
# legitimately touch nothing -- stwcx. with a clear reservation stores
# nothing (§5.4.3), the cache-control hints are no-ops in the model, and
# eciwx/ecowx can fault or no-op before any access. A candidate like that
# used to sail through the check and ship an out-of-window EA: the shipped
# smoke tier's six stwcx. vectors all did (one of them inside the reserved
# exception-vector page), and an external 601 core caught one at 0xFFFFFFFE,
# where a conforming implementation takes the 256 MB-crossing alignment
# exception the vector said would not happen. FORMAT.md §7.2 is categorical
# -- "every data effective address" lies inside the window -- so the EA is
# recomputed here, the way the model forms it, and checked no matter what
# the step did.
#
# All nine are X-forms: EA = (rA|0) + (rB). The string forms are NOT here:
# a zero-length lswx/stswx "cannot fault ... the check is skipped rather
# than run on n = 0" (the model, quoting §5.4.3), so its EA is dead; a
# nonzero-length one always accesses and is checked the ordinary way.
_EA_XFORM_MNEMONICS = frozenset({
    "stwcx.", "dcbt", "dcbtst", "dcbst", "dcbf", "dcbi", "dcbz", "icbi",
    "eciwx", "ecowx",
})


def derived_ea(inst, field_values: dict, initial: State) -> int | None:
    """The X-form EA of a window-rule-carrying candidate, or None."""
    if inst.mnemonic not in _EA_XFORM_MNEMONICS:
        return None
    ra = field_values.get("rA")
    rb = field_values.get("rB")
    if ra is None or rb is None:  # pragma: no cover - all nine are X-forms
        return None
    base = initial.regs.get(f"gpr{ra}", 0) if ra else 0
    index = initial.regs.get(f"gpr{rb}", 0)
    return (base + index) & 0xFFFF_FFFF


def build_state(rng: random.Random, seed: int) -> State:
    """A fully-specified input state for one candidate."""
    s = State()
    # Filling the window is load-bearing, not decorative: a load from zeroed
    # memory returns the same value wherever it reads, which hides the
    # instruction's dependency on its base register from the prober.
    fill_window(s, seed, size=FILL_SIZE)
    s.set("cia", CIA)
    s.set("msr", MSR_CORE)
    for i in range(32):
        s.set(f"gpr{i}", _gpr_pool(rng))
        # Mostly real floats; a minority of raw patterns so that
        # non-canonical encodings and signalling NaNs still occur.
        s.set(f"fpr{i}", rng.choice(_FP_CORNERS) if rng.random() < 0.85
              else rng.getrandbits(64))
    for i in range(8):
        s.set(f"cr{i}", rng.getrandbits(4))
    for f, w in (("so", 1), ("ov", 1), ("ca", 1), ("cmpb", 8), ("bc", 7)):
        s.set(f"xer.{f}", rng.getrandbits(w))
    s.set("lr", DATA_BASE)
    s.set("ctr", rng.choice([0, 1, 2, 0xFFFFFFFF]))
    # MQ is 601-only, and is seeded because the POWER holdover instructions
    # that core keeps read and write it as an operand (mul/div, the *q
    # shifts). No later core has it, nor anything like it: their
    # implementation-specific registers -- the HIDs, the breakpoint pair, the
    # performance monitor, the 750's L2 and thermal control -- are read by
    # mfspr and by nothing else, so seeding them would add noise to the
    # read-set analysis without making any instruction's result depend on
    # them. The time base is the one exception and is deliberately left alone:
    # it is timing state, frozen by the harness (generator/HARNESS.md §4), and
    # a vector that pinned it would be making a timing claim.
    if is_element("mq"):
        s.set("mq", rng.choice(_INT_CORNERS))
    # `sc` with this magic in GPR0 is the harness halt convention, not an
    # architectural system call (spec/FORMAT.md §12 item 6). Never generate it.
    if s.regs.get("gpr0") == 0x46000D1E:
        s.set("gpr0", 0)
    # VX and FEX are derived, so a candidate state must not contradict the
    # bits they summarize -- otherwise the vector pins an unreachable input.
    derive_fpscr_summary(s.regs)
    return s


def candidate_opcodes(inst, rng: random.Random, count: int):
    """Field-value combinations for one instruction, as encoded words.

    Never a uniform-random 32-bit word (the encoding-model rule in generator/encodings/README.md): every candidate is built
    from the instruction's own field model, so it always decodes back to the
    instruction under test.
    """
    seen = set()
    out = []
    for _ in range(count * 12):
        if len(out) >= count:
            break
        values = {}
        for f in inst.fields:
            k = f.kind
            if k in ("gpr", "fpr"):
                values[f.name] = rng.randrange(32)
            elif k == "crf":
                values[f.name] = rng.randrange(8)
            elif k in ("crbit", "bi"):
                values[f.name] = rng.randrange(32)
            elif k == "sr":
                values[f.name] = rng.randrange(16)
            elif k == "flag":
                values[f.name] = rng.randrange(2)
            elif k == "lbit":
                values[f.name] = 0  # only 0 is defined on a 32-bit 601
            elif k == "disp":
                values[f.name] = rng.randrange(-256, 257) & f.max
            elif k in ("sh", "mb", "me", "nb"):
                values[f.name] = rng.randrange(32)
            elif k == "to":
                values[f.name] = rng.randrange(32)
            elif k == "bo":
                # Only the defined BO encodings; invalid ones are model-choice.
                values[f.name] = rng.choice([0, 2, 4, 8, 12, 16, 18, 20])
            elif k == "sc_lo":
                values[f.name] = 2  # the only defined encoding
            elif k == "tbr":
                # mftb's TBR field is encoded like an SPR field but names a
                # two-element space: 268 (TBL) and 269 (TBU).  Drawing
                # uniformly over ten bits, as the fallback below does, would
                # name an unimplemented TBR ~998 times in 1000 and generate
                # almost nothing but no-ops.  TBR_NUMBERS and spr_field are
                # shared with generator/encodings/generate.py so the two
                # candidate builders cannot disagree about the domain.
                values[f.name] = enc_spr_field(rng.choice(TBR_NUMBERS))
            elif k in ("li", "bd"):
                # Keep branch targets inside the window.
                values[f.name] = rng.randrange(0, 64) & f.max
            else:
                values[f.name] = rng.randrange(f.max + 1)
        try:
            word = inst.encode(values)
        except Exception:
            continue
        if word in seen:
            continue
        seen.add(word)
        out.append((word, values))
    return out



# Numeric exception vectors -> the names the undefined-map predicates use.
_EXC_NAMES = {
    0x00000300: "dsi", 0x00000400: "isi", 0x00000600: "alignment",
    0x00000700: "program", 0x00000800: "fp-unavailable",
    0x00000900: "decrementer", 0x00000C00: "syscall", 0x00002000: "run-mode",
}


def build_context(inst, fields: dict, initial: State, result) -> dict:
    """Assemble the condition context the undefined map evaluates against.

    Keys are documented at the top of generator/undefined/entries.py. A key
    that is absent makes any predicate needing it fire **conservatively** --
    the output is marked undefined rather than asserted -- so omitting
    something costs sparseness, never correctness. That asymmetry is why this
    supplies what it can derive reliably and simply leaves out what it cannot.
    """
    ctx: dict = {}

    # Register numbers and option bits, straight from the encoding.
    for field_name, value in fields.items():
        key = field_name.lower()
        if key in ("rd", "ra", "rb", "rs", "frd", "fra", "frb", "frc", "frs",
                   "rc", "oe", "lk"):
            ctx[key] = value

    # ...and the values those registers held going in.
    for key, prefix in (("ra", "gpr"), ("rb", "gpr"), ("rs", "gpr"),
                        ("rd", "gpr"), ("fra", "fpr"), ("frb", "fpr"),
                        ("frc", "fpr"), ("frs", "fpr")):
        if key in ctx:
            ctx[f"{key}_value"] = initial.regs.get(f"{prefix}{ctx[key]}", 0)

    ctx["mq_value"] = initial.regs.get("mq", 0)   # 0 on cores without an MQ
    # Which core, and whether data translation is on: the undefined map's
    # verdicts are per-core (a misaligned stwcx. is boundedly undefined on
    # the 601 and a defined alignment exception on every later core), and
    # the 601's boundary rules depend on MSR[DT].
    ctx["core"] = state_mod.ACTIVE_CORE
    ctx["msr_dt"] = (initial.regs.get("msr", 0) >> 4) & 1
    ctx["xer_bc"] = initial.regs.get("xer.bc", 0)
    for bit in ("ve", "oe", "ue", "ze", "xe"):
        ctx[f"fpscr_{bit}"] = initial.regs.get(f"fpscr.{bit}", 0)

    # mfspr/mtspr carry the SPR *field*, whose halves are swapped relative to
    # the architectural number the map keys on.
    if "sprf" in fields:
        try:
            ctx["spr"] = spr_number(fields["sprf"])
        except Exception:
            pass

    if result.exception is not None:
        name = _EXC_NAMES.get(result.exception)
        if name:
            ctx["exception"] = name

    # `ea` names a memory element in some entries' output lists, so an entry
    # that applies without it raises rather than resolving conservatively. A
    # step can legitimately have no data access -- `stwcx.` whose reservation
    # was clear performs no store at all -- so fall back to the address the
    # instruction *would* have used, computed the way the model does:
    # (rA|0) + rB for the X-forms these entries cover.
    data = result.data_accesses()
    if data:
        ctx["ea"] = data[0].addr
    elif "ra" in ctx or "rb" in ctx:
        base = initial.regs.get(f"gpr{ctx['ra']}", 0) if ctx.get("ra") else 0
        index = initial.regs.get(f"gpr{ctx['rb']}", 0) if "rb" in ctx else 0
        ctx["ea"] = (base + index) & 0xFFFF_FFFF

    return ctx


def invalid_forms(inst, rng: random.Random, count: int):
    """Encodings the model rejects but the architecture calls merely undefined.

    MPC601UM §5.4.7 says an invalid form produces boundedly-undefined results
    *without* trapping; this model decodes it to `ILLEGAL` and takes a program
    exception. That divergence (the invalid-form divergence in spec/FORMAT.md) is why these must never enter a
    normative tier -- a vector asserting the trap would demand behaviour the
    architecture does not require. They ship in `model-choice/`, marked
    non-normative (decision D6), because what the model does here is worth
    publishing but is not a conformance claim.

    Built by setting reserved bits the model requires to be zero. The encoding
    layer knows which spans those are, and has *observed* that the model sends
    them to ILLEGAL rather than assuming it.
    """
    spans = inst.reserved
    if not spans:
        return []
    out, seen = [], set()
    for _ in range(count * 8):
        if len(out) >= count:
            break
        base_values = {}
        for f in inst.fields:
            base_values[f.name] = (0 if f.kind in ("lbit", "sc_lo")
                                   else rng.randrange(f.max + 1))
        try:
            word = inst.encode(base_values)
        except Exception:
            continue
        span = rng.choice(spans)
        hi, lo = span["sail_hi"], span["sail_lo"]
        width = hi - lo + 1
        pattern = rng.randrange(1, 1 << width)  # non-zero: that is the point
        word |= (pattern << lo)
        if word in seen or inst.matches(word):
            continue  # still a valid form -- not an invalid one
        seen.add(word)
        out.append((word, base_values))
    return out


def generate(
    mnemonic: str, count: int, seed: int, harness: Harness, tier: str = "smoke",
    verbose: bool = False, tracker=None, core: str = DEFAULT_CORE,
):
    """Generate verified vectors for one instruction. Returns (vectors, stats).

    `core` selects the encoding table, and so which mnemonics exist and how
    their fields decode. It must match the core `harness` was built for; main()
    proves that with probe_core before getting here.
    """
    t = table.load(table_path(core))
    if mnemonic not in t.mnemonics():
        raise SystemExit(f"unknown instruction {mnemonic!r} (try --list)")
    inst = t[mnemonic]

    rng = random.Random(seed)
    stats = Counter()
    vectors = []

    candidates = (invalid_forms(inst, rng, count * 3)
                  if tier == "model-choice"
                  else candidate_opcodes(inst, rng, count * 3))
    for idx, (word, field_values) in enumerate(candidates):
        if len(vectors) >= count:
            break
        stats["candidates"] += 1
        initial = build_state(rng, seed + idx)
        try:
            # Step once first. Every address a vector touches must lie inside
            # the declared window (the test-memory-window rules in spec/FORMAT.md), and a candidate that escapes it
            # is unusable -- so find that out before paying for the hundreds of
            # probe steps a full analysis costs.
            baseline = harness.step(initial, word)
            if any(not in_window(acc.addr, acc.width)
                   for acc in baseline.data_accesses()):
                stats["out-of-window"] += 1
                continue
            # The EA the instruction computed, whether or not it was used
            # (see _EA_XFORM_MNEMONICS above). Checked at full operand width:
            # an EA whose access would poke past the window edge is as
            # unusable as one wholly outside it.
            ea = derived_ea(inst, field_values, initial)
            if ea is not None and not in_window(ea, 4):
                stats["out-of-window"] += 1
                continue
            # Address-derived outputs are window-confined too (FORMAT.md
            # §7.2 names `dar` explicitly): an exception's DAR carries the
            # faulting EA, and a vector asserting one outside the window
            # reaches state the window contract says no vector touches. The
            # shipped lmw/ecowx smoke vectors shipped DARs like 0xFFFFFFD2
            # before this check existed.
            if "dar" in baseline.writes and not in_window(
                    baseline.final.regs.get("dar", 0)):
                stats["out-of-window"] += 1
                continue
            # A data access may not overlap the four opcode bytes at `cia`.
            # The runner places those itself (decision D1), so a vector that
            # also stated them in `initial.mem` would be specifying the same
            # bytes twice -- and `lswi r12,r11,0x1e` really does read them when
            # a walking-bit operand lands exactly on the window base.
            if any(acc.addr < CIA + 4 and CIA < acc.addr + acc.width
                   for acc in baseline.data_accesses()):
                stats["overlaps-opcode"] += 1
                continue
            a = analyze(harness, initial, word, seed=seed + idx, baseline=baseline)
        except FootprintOverflow:
            # The footprint was truncated because the access ran far outside
            # the window. Same disposition as an explicit out-of-window hit --
            # unusable, and counted, never silently dropped.
            stats["out-of-window"] += 1
            continue
        except HarnessError as e:
            stats["harness-error"] += 1
            if verbose:
                print(f"  harness error on {word:#010x}: {e}", file=sys.stderr)
            continue

        if not a.ok:
            # A self-fuzz failure means the derived read-set is incomplete.
            # Emitting it would produce a vector that fails nondeterministically
            # on a *correct* emulator, so it is dropped and reported.
            stats["selffuzz-rejected"] += 1
            print(
                f"  REJECTED {inst.mnemonic} {word:#010x}: self-fuzz -- "
                f"{a.selffuzz.first_divergence}",
                file=sys.stderr,
            )
            continue

        if a.inconclusive:
            stats["inconclusive-readset"] += 1

        reads = (a.reads
                 | READ_SET_FLOOR.get(inst.mnemonic, set())
                 | source_registers(inst, field_values))

        # For an invalid form the word no longer decodes to this instruction,
        # and printing the operands it *would* have had claims something the
        # model does not do -- it sends the word to ILLEGAL. Spell it the way
        # the model's own disassembler does.
        if inst.matches(word):
            try:
                asm = inst.disassemble(inst.decode(word))
            except Exception:
                asm = inst.mnemonic
        else:
            asm = f".long 0x{word:08X}"

        # Outputs the architecture leaves undefined must not be asserted: the
        # model necessarily picks one legal answer, and a vector that pinned it
        # would fail a correct emulator that picked another (the three output
        # categories in spec/RUNNING.md, category 3). Marked from the
        # citation-backed map, not by guesswork.
        #
        # Query the map with the *actual* form, not just the base mnemonic.
        # 38 entries are keyed on a suffixed spelling -- `clcs.`, `divwo.`,
        # `fctiwz.` -- and asking only for `clcs` silently matched none of
        # them, which is how `clcs.` shipped pinning CR0 as untouched when
        # the ch.10 folio calls it "Affected: Undefined (if Rc=1)". The
        # disassembly is the form the encoding actually selected.
        ctx = build_context(inst, field_values, initial, a.baseline)
        forms = {inst.mnemonic}
        if asm:
            forms.add(asm.split()[0])
        undef = sorted({
            e for form in forms
            for e in undefined_map.undefined_outputs(form, ctx)
        })
        # A memory location can only be undefined if the instruction actually
        # touched it. Some entries name `mem:<ea>` as their undefined output,
        # and `ea` is supplied from the registers when the step performed no
        # access at all -- `stwcx.` with a clear reservation stores nothing.
        # Left unfiltered that fabricates an undefined range at an address
        # nothing wrote, and for small register values it lands in the
        # exception-vector page, which vectors may never name. Neither
        # validator catches it, because both check `initial.mem`/`final.mem`
        # and `accesses` rather than the `undefined` list.
        touched = {
            m for acc in a.baseline.data_accesses()
            for m in (f"mem:0x{acc.addr:08X}+{acc.width}",)
        }
        undef = [e for e in undef if not e.startswith("mem:") or e in touched]
        # An undefined output is NOT filtered against the observed write-set,
        # and that is the whole point. The model's convention for an undefined
        # result is to leave the register unchanged (`p601_regs.sail` on MQ),
        # so the diff never sees a write -- yet the architecture says `mullw`
        # *does* write MQ, with a value it does not define. A vector that
        # omitted MQ would tell the runner to expect it unchanged and fail
        # every correct emulator that clobbers it. So the map's verdict is
        # unioned into the write-set rather than checked against it, and
        # `build_vector` then keeps those elements out of `final`.
        writes = a.writes | set(undef)
        if undef:
            stats["undefined-outputs"] += 1

        vectors.append(
            vector.build_vector(
                name=f"{inst.mnemonic} {len(vectors):04d}",
                opcode=word, asm=asm, initial=initial,
                result=a.baseline, reads=reads, writes=writes,
                undefined=undef,
            )
        )
        stats["emitted"] += 1
        if tracker is not None:
            tracker.observe(f"{inst.mnemonic}/{len(vectors) - 1}", inst.mnemonic,
                            field_values, initial, a.baseline)
        if a.baseline.exception is not None:
            stats["exception-outcomes"] += 1

    return vectors, stats


def _report(name: str, stats: Counter) -> None:
    line = f"{name}: {stats['emitted']}/{stats['candidates']}"
    for key, label in (
        ("out-of-window", "oow"),
        ("overlaps-opcode", "opcode-overlap"),
        ("selffuzz-rejected", "REJECTED"),
        ("inconclusive-readset", "inconcl"),
        ("harness-error", "ERR"),
        ("exception-outcomes", "exc"),
    ):
        if stats[key]:
            line += f" {label}={stats[key]}"
    print(line, flush=True)

    # Every candidate must be accounted for. An unexplained shortfall means a
    # drop path exists that nobody is counting, and an uncounted drop is
    # indistinguishable from coverage -- the one thing this pipeline must never
    # be quiet about.
    unaccounted = (
        stats["candidates"] - stats["emitted"]
        - stats["out-of-window"] - stats["overlaps-opcode"]
        - stats["selffuzz-rejected"] - stats["harness-error"]
    )
    if unaccounted:
        print(f"  WARNING: {unaccounted} candidate(s) dropped for an "
              f"uncounted reason", file=sys.stderr)


def _write(out: Path, mnemonic: str, tier: str, seed: int, version: str,
           vectors: list, compress: bool, core: str) -> Path:
    prov = emit.build_provenance(
        instruction=mnemonic, tier=tier, count=len(vectors), seed=seed,
        version=version, normative=(tier != "model-choice"), core=core,
        # No allow_dirty: a released vector must be reproducible from a pushed
        # model commit (the submodule-pinning rule in CONTRIBUTING.md), so generation fails rather than stamping a
        # commit nobody else can check out. Pass allow_dirty=True explicitly
        # for local experiments.
    )
    path = out / f"{emit.escape_mnemonic(mnemonic)}.json"
    return emit.write_file(path, prov, vectors, compress=compress)


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument(
        "--instruction", "-i", action="append", metavar="MNEMONIC",
        help="base mnemonic, e.g. add. Repeatable, or comma-separated. "
             "Omit to generate the whole tier -- every instruction the "
             "encoding table knows.",
    )
    p.add_argument("--count", "-n", type=int, default=20,
                   help="vectors per instruction (default 20)")
    p.add_argument("--seed", "-s", type=int, default=1)
    p.add_argument("--tier", default="smoke")
    p.add_argument("--out", "-o", type=Path, help="output directory")
    p.add_argument("--core", choices=CORES, default=DEFAULT_CORE,
                   help=f"which core to generate for (default {DEFAULT_CORE}). "
                        "Selects the instruction table, the state vocabulary "
                        "and, unless --harness says otherwise, the harness.")
    p.add_argument("--harness", type=Path, default=None,
                   help="harness binary (default: the one for --core). It is "
                        "probed and must agree with --core.")
    p.add_argument("--version", default="0.1.0-dev")
    p.add_argument("--uncompressed", action="store_true")
    p.add_argument("--list", action="store_true", help="list known instructions")
    p.add_argument("--verbose", "-v", action="store_true")
    p.add_argument("--bin-report", type=Path, metavar="PATH",
                   help="write the functional-bin fill report here (M3.7)")
    args = p.parse_args(argv)

    # The instruction set is per-core: the 601 has 206 encodings including the
    # POWER holdovers, the 603 has 185 including tlbld/tlbli, the rest 183.
    # Loading the wrong table would offer mnemonics the core decodes as
    # illegal, and hide the ones it added.
    known = sorted(table.load(table_path(args.core)).mnemonics())
    if args.list:
        print("\n".join(known))
        return 0

    if args.instruction:
        wanted: list[str] = []
        for item in args.instruction:
            wanted.extend(m.strip() for m in item.split(",") if m.strip())
        unknown = [m for m in wanted if m not in known]
        if unknown:
            print(f"unknown instruction(s): {', '.join(unknown)} (try --list)",
                  file=sys.stderr)
            return 2
        whole_tier = False
    else:
        # No --instruction means the whole tier. This is the mode `make
        # generate` and the CI model-bump review use: a tier is only
        # comparable against a previous one if it covers the same ground.
        wanted, whole_tier = known, True
        print(f"generating the whole {args.tier} tier: {len(wanted)} "
              f"instruction(s), {args.count} vectors each", flush=True)

    totals: Counter = Counter()
    written = 0
    tracker = binfill.BinTracker() if args.bin_report else None
    # Which harness, and PROVE it is the core we were asked for.  A --harness
    # pointing at another core would otherwise produce vectors decoded with
    # one core's table, described with its vocabulary, and stamped with its
    # name, while actually stepping a different processor -- wrong in a way
    # nothing downstream could detect.  probe_core asks the binary itself
    # rather than trusting its path.
    binary = args.harness or harness_path(args.core)
    if not Path(binary).exists():
        print(f"harness not found: {binary}\n"
              f"  build it with:  make harness CORE={args.core}",
              file=sys.stderr)
        return 2
    actual = probe_core(binary)
    if actual != args.core:
        print(f"harness/core mismatch: --core {args.core} but {binary} "
              f"is {actual or 'a core this generator does not know'}.\n"
              f"  build the right one:  make harness CORE={args.core}",
              file=sys.stderr)
        return 2
    kwargs = {"binary": binary}

    # Switch the state vocabulary to this core, now that the harness has been
    # proved to be it. Everything downstream -- State, the read-set analysis,
    # the randomization envelope -- reads the module-level ELEMENTS this sets.
    select_core(args.core)
    # One harness process for the entire run: startup is ~5 ms against ~14 us
    # per step, so a process per instruction would dominate the whole job.
    with Harness(**kwargs) as h:
        for mnemonic in wanted:
            try:
                vectors, stats = generate(
                    mnemonic, args.count, args.seed, h, args.tier, args.verbose,
                    tracker=tracker, core=args.core,
                )
            except HarnessError as e:
                # One instruction failing must not lose the rest of the tier.
                print(f"{mnemonic}: HARNESS ERROR {e}", file=sys.stderr)
                totals["failed-instructions"] += 1
                continue
            totals.update(stats)
            _report(mnemonic, stats)
            if not vectors:
                totals["empty-instructions"] += 1
                continue
            if args.out:
                path = _write(args.out, mnemonic, args.tier, args.seed,
                              args.version, vectors, not args.uncompressed,
                              args.core)
                written += 1
                if not whole_tier:
                    print(f"wrote {path} ({path.stat().st_size} bytes)")

    if whole_tier or len(wanted) > 1:
        print(f"--- {totals['emitted']} vectors from {totals['candidates']} "
              f"candidates across {len(wanted)} instruction(s)")
        for key in ("out-of-window", "selffuzz-rejected",
                    "inconclusive-readset", "harness-error",
                    "empty-instructions", "failed-instructions"):
            if totals[key]:
                print(f"---   {key}: {totals[key]}")
        if args.out:
            print(f"--- wrote {written} file(s) to {args.out}")

    if tracker is not None:
        args.bin_report.parent.mkdir(parents=True, exist_ok=True)
        args.bin_report.write_text(tracker.report(), encoding="utf-8")
        print(f"--- bin fill report: {args.bin_report}")

    if not totals["emitted"]:
        print("no vectors emitted", file=sys.stderr)
        return 1
    # An instruction that produced nothing is a gap in the tier, not a success.
    return 1 if totals["failed-instructions"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
