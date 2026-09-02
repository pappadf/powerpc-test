"""Canonical architected state: element vocabulary and encoding, per core.

The element names and widths here are the closed vocabulary defined in
docs/DECISIONS.md §3.2/§3.3. The harness, the reference runner, the spec, and
this generator all speak it; nothing may add a name without changing that
document first.

THE VOCABULARY IS PER-CORE, because the state is. Everything the 32-bit
PowerPC architecture defines -- the GPRs and FPRs, CR, XER, FPSCR, the MSR and
the exception registers, the segment registers -- is common to all five cores
the oracle models, and is in COMMON_ELEMENTS below. What differs is the
implementation-specific tail: the 601 has MQ, the RTC and one unified BAT
array, while the 603, 604, 604e and 750 have the time base and split
IBAT/DBAT arrays plus their own HIDs, breakpoint, performance monitor and
thermal registers. CORE_ELEMENTS holds that tail, one entry per core, in the
same ORDER the harness registers them (powerpc-sail c/harness.c), because the
order is what makes flat reporting deterministic.

Verified against powerpc-sail (model/ppc_regs.sail, model/cores/*/, and
c/harness.c, which is the definition of what the harness will actually name).
"""

from __future__ import annotations

import random
import re
from dataclasses import dataclass, field

# --- Element table ----------------------------------------------------------

# FPSCR named fields -> width. Sail (dec) bit positions are in DECISIONS.md
# §3.3; only the widths matter here, since the harness does the bit packing.
# `fpcc` is deliberately absent: it is fprf[3:0], and listing both would let a
# vector pin the same bits twice with contradictory values.
#
# This is the 601's set. VXSOFT (manual bit 21), VXSQRT (22) and NI (29) are
# "not implemented in the 601" (MPC601UM Table 2-1) but exist on every later
# core (MPCFPE32B Table 2-4; core_fpscr_implemented in the model), so
# elements_for() splices them in for those cores -- in the harness's
# registration order, which is bit order: vxsoft/vxsqrt between fprf and
# vxcvi, ni between xe and rn.
FPSCR_FIELDS = {
    "fx": 1, "fex": 1, "vx": 1, "ox": 1, "ux": 1, "zx": 1, "xx": 1,
    "vxsnan": 1, "vxisi": 1, "vxidi": 1, "vxzdz": 1, "vximz": 1, "vxvc": 1,
    "fr": 1, "fi": 1, "fprf": 5, "vxcvi": 1,
    "ve": 1, "oe": 1, "ue": 1, "ze": 1, "xe": 1, "rn": 2,
}

#: The post-601 additions: element name -> (insert before, width).
FPSCR_FIELDS_PPC32 = {
    "fpscr.vxsoft": ("fpscr.vxcvi", 1),
    "fpscr.vxsqrt": ("fpscr.vxcvi", 1),
    "fpscr.ni": ("fpscr.rn", 1),
}

XER_FIELDS = {"so": 1, "ov": 1, "ca": 1, "cmpb": 8, "bc": 7}


def _build_elements() -> dict[str, int]:
    """Map every flat element name to its width in bits."""
    e: dict[str, int] = {}
    for n in range(32):
        e[f"gpr{n}"] = 32
        e[f"fpr{n}"] = 64
    for n in range(8):
        e[f"cr{n}"] = 4
    for n in range(4):
        e[f"sprg{n}"] = 32
    for n in range(16):
        e[f"sr{n}"] = 32
    for name, w in XER_FIELDS.items():
        e[f"xer.{name}"] = w
    for name, w in FPSCR_FIELDS.items():
        e[f"fpscr.{name}"] = w
    for name in (
        "cia", "nia", "lr", "ctr", "msr", "srr0", "srr1", "dar", "dsisr",
        "dec", "sdr1", "ear",
    ):
        e[name] = 32
    # The reservation is a bare valid flag. No core here has an
    # architecturally observable reserved address from a single processor --
    # ppc_mem.sail is explicit that stwcx. succeeds on the flag alone -- so v1
    # carries no address. See DECISIONS.md §1.
    e["reservation"] = 1
    return e


#: Names shared by every core, in flat-report order.
COMMON_ELEMENTS: dict[str, int] = _build_elements()

#: The implementation-specific tail, per core, in the order powerpc-sail's
#: c/harness.c registers them. Every name here is 32 bits wide.
#:
#: p601   MQ and the RTC are POWER holdovers; BATU/BATL is ONE unified array
#:        serving both instruction and data accesses; HID0/HID1/IABR/DABR/PIR
#:        are its HID-based debug facilities.
#: p603   the time base, split IBAT/DBAT arrays, and the seven software table
#:        search registers -- this is the only core that reloads its TLBs in
#:        software. No DABR and no PIR.
#: p604   adds the architected DABR, the PIR, and a performance monitor.
#: p604e  the 604 plus HID1, MMCR1 and PMC3/PMC4.
#: p750   the 604e's monitor with user-readable mirrors (which are reads of
#:        the same registers and so are not separate elements), no SDA and no
#:        PIR, plus L2 cache control and the thermal assist unit.
def _bats(prefix: str) -> list[str]:
    return [f"{prefix}{n}" for n in range(4)]


_PPC32_SHARED = ["tbu", "tbl"] + _bats("ibatu") + _bats("ibatl") \
                + _bats("dbatu") + _bats("dbatl") + ["hid0", "iabr"]

CORE_ELEMENTS: dict[str, tuple[str, ...]] = {
    "p601": tuple(
        ["rtcu", "rtcl"] + _bats("batu") + _bats("batl")
        + ["mq", "hid0", "hid1", "iabr", "dabr", "pir"]
    ),
    "p603": tuple(
        _PPC32_SHARED
        + ["hid1", "dmiss", "imiss", "dcmp", "icmp", "hash1", "hash2", "rpa"]
    ),
    "p604": tuple(
        _PPC32_SHARED
        + ["dabr", "pir", "mmcr0", "pmc1", "pmc2", "sia", "sda"]
    ),
    "p604e": tuple(
        _PPC32_SHARED
        + ["dabr", "hid1", "pir", "mmcr0", "mmcr1",
           "pmc1", "pmc2", "pmc3", "pmc4", "sia", "sda"]
    ),
    "p750": tuple(
        _PPC32_SHARED
        + ["dabr", "hid1", "mmcr0", "mmcr1",
           "pmc1", "pmc2", "pmc3", "pmc4", "sia",
           "l2cr", "thrm1", "thrm2", "thrm3", "ictc"]
    ),
}

CORES: tuple[str, ...] = tuple(CORE_ELEMENTS)

#: The default core, and the one vectors/smoke/ was generated against.
DEFAULT_CORE = "p601"


def elements_for(core: str = DEFAULT_CORE) -> dict[str, int]:
    """The full element vocabulary for one core, common part first."""
    if core not in CORE_ELEMENTS:
        raise ValueError(f"unknown core {core!r}; known: {', '.join(CORES)}")
    e: dict[str, int] = {}
    for name, w in COMMON_ELEMENTS.items():
        if core != "p601":
            for extra, (before, width) in FPSCR_FIELDS_PPC32.items():
                if name == before:
                    e[extra] = width
        e[name] = w
    # `reservation` is the last common element and stays last overall, so the
    # core's own registers are spliced in ahead of it.
    reservation = e.pop("reservation")
    for name in CORE_ELEMENTS[core]:
        e[name] = 32
    e["reservation"] = reservation
    return e


#: THE ACTIVE VOCABULARY. Defaults to the 601's; select_core() switches it.
#:
#: A module-level dict rather than a parameter threaded through every
#: signature because that is how the rest of the generator already reads it --
#: readset.py and replay.py both do `from .state import ELEMENTS` and iterate
#: it, and is_element/width_of/is_randomizable below close over it. One switch
#: at startup is easier to reason about, and to verify, than a `core` argument
#: on two dozen functions.
ELEMENTS: dict[str, int] = elements_for(DEFAULT_CORE)

#: Which core ELEMENTS currently describes. Read it rather than assuming.
ACTIVE_CORE: str = DEFAULT_CORE


def select_core(core: str) -> None:
    """Switch the active vocabulary to `core`.

    Call ONCE, before generating anything. The generator's driver does this
    right after parsing --core and after proving the harness agrees
    (generate.py main); nothing else should.

    ELEMENTS is mutated IN PLACE, deliberately: importers bind the dict object
    with `from .state import ELEMENTS`, so rebinding the name here would leave
    them pointing at the old one and the vocabulary would silently disagree
    between modules -- the generator would send a 601 element to a 750 harness
    and only find out from an ERR line, if at all.
    """
    global ACTIVE_CORE
    new = elements_for(core)
    ELEMENTS.clear()
    ELEMENTS.update(new)
    ACTIVE_CORE = core

MEM_ELEMENT_RE = re.compile(r"^mem:0x([0-9A-Fa-f]+)\+(\d+)$")


def is_element(name: str) -> bool:
    return name in ELEMENTS or MEM_ELEMENT_RE.match(name) is not None


def width_of(name: str) -> int:
    """Width in bits of a flat element name, memory ranges included."""
    if name in ELEMENTS:
        return ELEMENTS[name]
    m = MEM_ELEMENT_RE.match(name)
    if m:
        return int(m.group(2)) * 8
    raise KeyError(f"unknown state element: {name!r}")


def mem_element(addr: int, width_bytes: int) -> str:
    return f"mem:0x{addr:08X}+{width_bytes}"


# Elements a runner may randomize (the randomization envelope in spec/RUNNING.md). Everything else is held at
# vector-specified or safe defaults: MSR is always fully specified; the MMU
# and debug registers have side effects on translation and breakpointing;
# RTC/DEC move on their own on real hardware; PIR and EAR are not meaningfully
# randomizable across implementations.
_NON_RANDOMIZABLE_EXACT = {
    "msr", "sdr1", "ear", "hid0", "hid1", "iabr", "dabr", "pir",
    "dec", "rtcu", "rtcl", "cia", "nia", "reservation",
    # FPSCR's two summary bits are *derived*, not stored: VX is the OR of the
    # invalid-operation bits and FEX the OR of the enabled exceptions, and
    # MPC601UM Table 2-1 says of both "this is not a sticky bit" and that
    # mtfsf/mtfsfi/mtfsb0/mtfsb1 "cannot set or clear" them explicitly.
    # Randomizing them independently of the bits they derive from builds an
    # initial state no 601 can be in -- VX = 0 while VXSNAN = 1 -- and any
    # implementation that recomputes them, as the manual describes, then fails
    # on the randomizer's choice rather than on its own behaviour. Reported
    # against `mtfsb0`/`mtfsb1` by an external 601 core, and it would have hit
    # every FPSCR-touching instruction as the tier grew.
    "fpscr.vx", "fpscr.fex",
    # NI (post-601 cores) enables the non-IEEE mode, whose semantics --
    # flushing denormalized results -- the model does not implement: the bit
    # is state only (powerpc-sail README). A randomized NI = 1 would make an
    # implementation that honours the mode diverge from a vector asserting
    # IEEE results, so it stays at the vector-specified value (0 unless a
    # vector deliberately sets it).
    "fpscr.ni",
}


def is_randomizable(name: str) -> bool:
    """Whether an unlisted element may be randomized for CORE-family vectors.

    The mmu/ family overrides this: there the translation state is listed
    input and is never randomizable (the mmu/ family design in spec/FORMAT.md), which is why RUNNING.md
    defines the envelope per family rather than globally.
    """
    if name in _NON_RANDOMIZABLE_EXACT:
        return False
    if name.startswith(("sr", "batu", "batl")) and not name.startswith("srr"):
        return False
    return name in ELEMENTS


def format_value(name: str, value: int) -> str:
    """Hex string, 0x-prefixed and zero-padded to the element's full width."""
    bits = width_of(name)
    digits = max(1, (bits + 3) // 4)
    mask = (1 << bits) - 1
    return f"0x{value & mask:0{digits}X}"


def parse_value(text: str) -> int:
    return int(text.replace("_", ""), 16)


# Decision D7 (docs/DECISIONS.md §5): the test memory window.
WINDOW_BASE = 0x0010_0000
WINDOW_SIZE = 0x0001_0000
RESERVED_END = 0x0000_2FFF  # exception vectors; never a data target


def in_window(addr: int, width: int = 1) -> bool:
    return WINDOW_BASE <= addr and addr + width <= WINDOW_BASE + WINDOW_SIZE


def fill_window(
    state: "State", seed: int, base: int = WINDOW_BASE, size: int = WINDOW_SIZE
) -> None:
    """Fill the test memory window with pseudo-random bytes.

    Not cosmetic. A load from zero-filled memory produces the same result no
    matter where it reads, so read-set probing cannot see that the instruction
    depends on its base register: perturbing the address changes nothing
    observable, the dependency is missed, and the emitted vector omits an
    input it genuinely reads. Filling the window makes every distinct address
    produce a distinct value, which is what makes the dependency visible.

    Deterministic in `seed`, so a vector's inputs are reproducible.
    """
    rng = random.Random(seed ^ 0x1D0F7A11)
    state.write_bytes(base, bytes(rng.getrandbits(8) for _ in range(size)))


# The invalid-operation bits VX summarizes: manual bits 7-12 and 21-23
# (`fpscr_invalid_bits` in model/ppc_insts_fp.sail). VXSOFT and VXSQRT are
# unimplemented on the 601 and are not elements there; on the later cores
# they are, and they summarize like the rest -- derive_fpscr_summary consults
# the ACTIVE vocabulary so the same code serves both.
_VX_INPUTS = ("vxsnan", "vxisi", "vxidi", "vxzdz", "vximz", "vxvc", "vxcvi",
              "vxsoft", "vxsqrt")

# The (exception, enable) pairs FEX summarizes.
_FEX_PAIRS = (("ox", "oe"), ("ux", "ue"), ("zx", "ze"), ("xx", "xe"))


def derive_fpscr_summary(regs: dict[str, int]) -> None:
    """Recompute FPSCR's VX and FEX from the bits they summarize, in place.

    They are **derived, not stored**: MPC601UM Table 2-1 says of both "this is
    not a sticky bit", and that `mtfsf`/`mtfsfi`/`mtfsb0`/`mtfsb1` "cannot set
    or clear" them explicitly. The model recomputes them on every FPSCR write
    (`fpscr_update_summary`).

    A runner that randomizes unlisted FPSCR fields must therefore recompute
    these rather than pick them, or it builds a state no 601 can be in -- VX = 0
    with VXSNAN = 1 -- and then fails any implementation that derives them, on
    the randomizer's choice rather than on the implementation's behaviour. An
    external 601 core hit exactly that on `mtfsb0`/`mtfsb1`.
    """
    vx = any(regs.get(f"fpscr.{n}", 0) for n in _VX_INPUTS
             if f"fpscr.{n}" in ELEMENTS)
    regs["fpscr.vx"] = int(vx)
    regs["fpscr.fex"] = int(
        (vx and regs.get("fpscr.ve", 0))
        or any(regs.get(f"fpscr.{x}", 0) and regs.get(f"fpscr.{e}", 0)
               for x, e in _FEX_PAIRS)
    )


@dataclass
class State:
    """A (possibly sparse) machine state: element values plus memory bytes."""

    regs: dict[str, int] = field(default_factory=dict)
    mem: dict[int, int] = field(default_factory=dict)  # address -> byte

    def copy(self) -> "State":
        return State(dict(self.regs), dict(self.mem))

    def set(self, name: str, value: int) -> None:
        if not is_element(name):
            raise KeyError(f"unknown state element: {name!r}")
        self.regs[name] = value & ((1 << width_of(name)) - 1)

    def write_bytes(self, addr: int, data: bytes) -> None:
        for i, b in enumerate(data):
            self.mem[addr + i] = b

    def read_bytes(self, addr: int, n: int) -> bytes:
        return bytes(self.mem.get(addr + i, 0) for i in range(n))

    def diff(self, other: "State") -> list[str]:
        """Flat element names whose value differs between self and other.

        Memory differences are reported byte-granular as mem:0xADDR+1; the
        caller coalesces if it wants ranges.
        """
        changed = [
            name
            for name in set(self.regs) | set(other.regs)
            if self.regs.get(name, 0) != other.regs.get(name, 0)
        ]
        for addr in set(self.mem) | set(other.mem):
            if self.mem.get(addr, 0) != other.mem.get(addr, 0):
                changed.append(mem_element(addr, 1))
        return sorted(changed)
