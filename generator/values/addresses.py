"""Address boundary-value library, generated **relative to the memory window**.

The test-memory-window rules in spec/FORMAT.md is emphatic: "Boundary-value addresses (§8.3 — alignment and
page-crossing cases) are generated *relative to the window*, not absolute."
Absolute addresses would bake one window placement into the vectors and break
the escape hatch that lets a system which cannot supply the default window
regenerate with a different one.  So every corner in this module is an
**offset**, and :class:`Window` resolves offsets against a base at emission
time.

The default window is the D7 decision in ``docs/DECISIONS.md``::

    window base   0x00100000
    window size   0x00010000   (64 KiB = 16 pages of 4 KiB)
    reserved      0x00000000 - 0x00002FFF   exception vectors, never a target

Two invariants are enforced by :meth:`Window.check`, and the test-suite asserts
them over every corner this module can produce:

1. every byte an access touches lies inside the window;
2. no access ever touches the reserved exception-vector page range.

Both are checked against the *whole span* of the access, not just its first
byte, so a page-crossing 8-byte access at the very end of the window is
rejected rather than silently truncated.
"""

from dataclasses import dataclass
from typing import Dict, Iterator, List, Optional, Sequence, Tuple

#: Normative constants (docs/DECISIONS.md §5).
DEFAULT_WINDOW_BASE = 0x00100000
DEFAULT_WINDOW_SIZE = 0x00010000
RESERVED_START = 0x00000000
RESERVED_END = 0x00002FFF          # inclusive

PAGE_SIZE = 0x1000                 # 4 KiB, the 601's page size (MPC601UM §6.2)
SEGMENT_SIZE = 0x10000000          # 256 MiB, selected by EA[0:3] (§6.10)
CACHE_SECTOR = 0x20                # 32-byte sector: dcbz's unit (ppc_insts_cache.sail)

ACCESS_WIDTHS = (1, 2, 4, 8)       # byte, halfword, word, doubleword (lfd/stfd)


class AddressOutOfWindow(ValueError):
    """Raised when a corner would resolve outside the window or into the vectors."""


@dataclass(frozen=True)
class AddressCorner:
    """One address corner, expressed as an offset from the window base.

    ``offset``  first byte touched, relative to the window base.
    ``width``   width of the individual access in bytes (1/2/4/8).
    ``span``    total bytes touched, for string/multiple instructions whose
                operand is longer than one access (defaults to ``width``).
    ``kind``    ``alignment`` | ``page-cross`` | ``window-edge`` | ``segment`` |
                ``code`` | ``cache`` | ``span``
    ``why``     the bug class this corner catches.
    """

    name: str
    offset: int
    width: int
    kind: str
    why: str
    span: Optional[int] = None

    @property
    def nbytes(self) -> int:
        """Total number of bytes the operand touches."""
        return self.width if self.span is None else self.span

    @property
    def misalignment(self) -> int:
        """``offset mod width`` — 0 for a naturally aligned access."""
        return self.offset % self.width

    def crosses_page(self) -> bool:
        """Does the operand straddle a 4 KiB page boundary?"""
        return (self.offset // PAGE_SIZE) != ((self.offset + self.nbytes - 1) // PAGE_SIZE)


@dataclass(frozen=True)
class Window:
    """A test memory window: the base and size a vector set was generated for."""

    base: int = DEFAULT_WINDOW_BASE
    size: int = DEFAULT_WINDOW_SIZE

    @property
    def end(self) -> int:
        """First address *past* the window."""
        return self.base + self.size

    @property
    def pages(self) -> int:
        """Number of whole 4 KiB pages in the window."""
        return self.size // PAGE_SIZE

    def resolve(self, corner: AddressCorner) -> int:
        """Absolute address of ``corner`` in this window, validated."""
        addr = self.base + corner.offset
        self.check(addr, corner.nbytes, corner.name)
        return addr

    def contains(self, addr: int, nbytes: int = 1) -> bool:
        """Does the whole ``nbytes`` span lie inside the window?"""
        return nbytes >= 1 and addr >= self.base and addr + nbytes <= self.end

    def check(self, addr: int, nbytes: int = 1, what: str = "address") -> int:
        """Validate an absolute access; return it, or raise AddressOutOfWindow."""
        if nbytes < 1:
            raise AddressOutOfWindow("%s: zero-length access" % what)
        last = addr + nbytes - 1
        if not self.contains(addr, nbytes):
            raise AddressOutOfWindow(
                "%s: [0x%08X, 0x%08X] escapes the window [0x%08X, 0x%08X)"
                % (what, addr, last, self.base, self.end))
        if addr <= RESERVED_END and last >= RESERVED_START:
            raise AddressOutOfWindow(
                "%s: [0x%08X, 0x%08X] overlaps the reserved exception-vector "
                "range [0x%08X, 0x%08X]"
                % (what, addr, last, RESERVED_START, RESERVED_END))
        return addr


DEFAULT_WINDOW = Window()


# ---------------------------------------------------------------------------
# Corner generators.  Each takes the window so that a regeneration with a
# different base/size produces the corresponding corners rather than the same
# absolute addresses.
# ---------------------------------------------------------------------------

def _fits(window: Window, corner: AddressCorner) -> bool:
    """Does the whole operand fit inside ``window``?

    Generators filter with this rather than raising, so that a regeneration
    with a small or oddly placed window silently drops the corners that cannot
    exist there instead of failing.  ``all_corners`` then re-validates what
    survives, so a corner that escapes despite the filter is still a hard error.
    """
    return corner.offset >= 0 and window.contains(window.base + corner.offset,
                                                  corner.nbytes)


def _anchor_page(window: Window) -> int:
    """Offset of a page comfortably inside the window.

    Alignment corners want a page that is neither the first nor the last, so
    that a misalignment of a few bytes in either direction stays in the window
    and the corner tests alignment rather than the window edge.
    """
    return PAGE_SIZE * (window.pages // 2) if window.pages >= 3 else 0


def alignment_corners(window: Window = DEFAULT_WINDOW,
                      widths: Sequence[int] = ACCESS_WIDTHS) -> List[AddressCorner]:
    """Aligned and every misaligned offset, for each access width.

    Bug class: the 601 takes an alignment exception only for *some* misaligned
    accesses (string/multiple operands, dcbz with W or I set, lscbx crossing a
    page) and performs the rest as written.  An emulator that either always
    traps or never traps on misalignment passes every naturally aligned vector,
    so every misalignment residue for every width has to be named explicitly.
    """
    anchor = _anchor_page(window)
    out: List[AddressCorner] = []
    for w in widths:
        for k in range(w):
            out.append(AddressCorner(
                name="align_w%d_off%d" % (w, k),
                offset=anchor + w * 4 + k,
                width=w,
                kind="alignment",
                why=("%d-byte access misaligned by %d (%s).  Exercises the "
                     "alignment decision for this width without touching a page "
                     "boundary."
                     % (w, k, "naturally aligned" if k == 0 else "misaligned")),
            ))
    return [c for c in out if _fits(window, c)]


def page_crossing_corners(window: Window = DEFAULT_WINDOW,
                          widths: Sequence[int] = ACCESS_WIDTHS) -> List[AddressCorner]:
    """Accesses that straddle a 4 KiB page boundary, plus the two abutting cases.

    Bug class: a page crossing is where alignment exceptions actually fire and
    (in the ``mmu/`` family) where one instruction needs two translations.  The
    "last byte before" and "first byte after" corners are included because they
    are the off-by-one neighbours of the crossing and must *not* trap.
    """
    out: List[AddressCorner] = []
    boundary = PAGE_SIZE if window.pages >= 2 else None
    if boundary is None:
        return out
    for w in widths:
        if w > 1:
            for k in range(1, w):
                out.append(AddressCorner(
                    name="pagecross_w%d_split%d" % (w, k),
                    offset=boundary - k,
                    width=w,
                    kind="page-cross",
                    why=("%d-byte access with %d byte(s) in the first page and %d "
                         "in the next.  Every split of the operand across the "
                         "boundary is a distinct case for an implementation that "
                         "splits accesses by byte lane." % (w, k, w - k)),
                ))
        out.append(AddressCorner(
            name="pagelast_w%d" % w,
            offset=boundary - w,
            width=w,
            kind="page-cross",
            why=("%d-byte access ending exactly on the last byte of a page: the "
                 "off-by-one neighbour of a crossing, which must NOT trap." % w),
        ))
        out.append(AddressCorner(
            name="pagefirst_w%d" % w,
            offset=boundary,
            width=w,
            kind="page-cross",
            why=("%d-byte access starting exactly on a page boundary: the other "
                 "off-by-one neighbour." % w),
        ))
    return [c for c in out if _fits(window, c)]


def window_edge_corners(window: Window = DEFAULT_WINDOW,
                        widths: Sequence[int] = ACCESS_WIDTHS) -> List[AddressCorner]:
    """The first and last access of each width that still fits in the window.

    Bug class: address arithmetic that wraps or sign-extends.  The last access
    is the one that catches an emulator computing ``base + size`` and reading
    one byte too far; the first catches a base-register update applied in the
    wrong direction.
    """
    out: List[AddressCorner] = []
    for w in widths:
        out.append(AddressCorner(
            name="window_start_w%d" % w,
            offset=0,
            width=w,
            kind="window-edge",
            why="First %d-byte access in the window (offset 0)." % w,
        ))
        out.append(AddressCorner(
            name="window_end_w%d" % w,
            offset=window.size - w,
            width=w,
            kind="window-edge",
            why=("Last %d-byte access that fits: its final byte is the window's "
                 "final byte.  One byte further escapes the window." % w),
        ))
    return [c for c in out if _fits(window, c)]


def segment_boundary_corners(window: Window = DEFAULT_WINDOW,
                             widths: Sequence[int] = ACCESS_WIDTHS) -> List[AddressCorner]:
    """Accesses adjacent to (or crossing) a 256 MiB segment boundary.

    A segment boundary falls inside the window only if the window happens to
    straddle a multiple of 256 MiB.  **With the default window (64 KiB at 1 MiB)
    it does not**, so this returns the *closest approach* corners instead of
    crossings: the accesses nearest the enclosing segment's start and end that
    are still inside the window.

    That is deliberate and is an honest limitation, not an omission:

    * core vectors run with translation off (the translation-off rule for core vectors in spec/RUNNING.md), where a segment
      boundary has no architectural effect at all — segment registers are only
      consulted when ``MSR[DT]``/``MSR[IT]`` is set;
    * a real segment crossing is an ``mmu/``-family concern (the mmu/ family design in spec/FORMAT.md), and
      that family chooses its own effective addresses freely — only *physical*
      addresses must stay in the window.

    A window placed across a segment boundary (a legitimate regeneration) does
    produce true crossing corners here, which is why the crossing logic exists.
    """
    out: List[AddressCorner] = []
    first_boundary = ((window.base // SEGMENT_SIZE) + 1) * SEGMENT_SIZE
    if window.base < first_boundary < window.end:
        rel = first_boundary - window.base
        for w in widths:
            if w > 1:
                out.append(AddressCorner(
                    name="segcross_w%d" % w,
                    offset=rel - w // 2,
                    width=w,
                    kind="segment",
                    why=("%d-byte access straddling a 256 MiB segment boundary: "
                         "with translation on this needs two segment registers."
                         % w),
                ))
            out.append(AddressCorner(
                name="seglast_w%d" % w,
                offset=rel - w,
                width=w,
                kind="segment",
                why="Last %d-byte access inside the lower segment." % w,
            ))
            out.append(AddressCorner(
                name="segfirst_w%d" % w,
                offset=rel,
                width=w,
                kind="segment",
                why="First %d-byte access inside the upper segment." % w,
            ))
        return [c for c in out if _fits(window, c)]

    # No boundary inside the window: emit the closest-approach corners.
    seg_start = (window.base // SEGMENT_SIZE) * SEGMENT_SIZE
    for w in widths:
        out.append(AddressCorner(
            name="seg_nearest_low_w%d" % w,
            offset=0,
            width=w,
            kind="segment",
            why=("Closest approach to the enclosing segment's start "
                 "(0x%08X, %d bytes below the window).  The default window "
                 "contains no segment boundary; true crossings belong to the "
                 "mmu/ family (the mmu/ family design in spec/FORMAT.md)."
                 % (seg_start, window.base - seg_start)),
        ))
        out.append(AddressCorner(
            name="seg_nearest_high_w%d" % w,
            offset=window.size - w,
            width=w,
            kind="segment",
            why=("Closest approach to the enclosing segment's end "
                 "(0x%08X)." % (seg_start + SEGMENT_SIZE - 1)),
        ))
    return [c for c in out if _fits(window, c)]


def string_span_corners(window: Window = DEFAULT_WINDOW,
                        spans: Sequence[int] = (4, 5, 32, 128)) -> List[AddressCorner]:
    """Long operands (lmw/stmw, lswi/lswx/stswi/stswx, lscbx).

    Bug class: these instructions move up to 128 bytes and the 601's alignment
    rule for them is *not* the ordinary one.  ``lscbx`` in particular takes an
    alignment exception if "any portion of the entire string crosses into the
    next 4-Kbyte page ... regardless of the starting address, even if the
    operand starts on a word boundary" (§5.4.6.1.4) — so a word-aligned start
    is not enough to make the operand legal, and only a corner that places the
    *end* of a long operand across the boundary finds an implementation that
    checks only the start.
    """
    out: List[AddressCorner] = []
    boundary = PAGE_SIZE if window.pages >= 2 else window.size
    for span in spans:
        out.append(AddressCorner(
            name="span%d_aligned_inpage" % span,
            offset=boundary - PAGE_SIZE // 2,
            width=4,
            span=span,
            kind="span",
            why=("%d-byte operand entirely inside one page, word-aligned: the "
                 "legal baseline this family must complete." % span),
        ))
        out.append(AddressCorner(
            name="span%d_ends_on_boundary" % span,
            offset=boundary - span,
            width=4,
            span=span,
            kind="span",
            why=("%d-byte operand whose last byte is the last byte of the page: "
                 "must NOT trap, the off-by-one neighbour of a crossing." % span),
        ))
        # A word-aligned start can only cross when the operand is longer than a
        # word; for a 4-byte operand the crossing case is necessarily
        # misaligned, which is still exactly what §5.4.6.1.4 is about.
        if span > 4:
            cross_offset, aligned = boundary - span + 4, True
        else:
            cross_offset, aligned = boundary - span + 1, False
        out.append(AddressCorner(
            name="span%d_crosses_page" % span,
            offset=cross_offset,
            width=4,
            span=span,
            kind="span",
            why=("%d-byte operand starting %s but ending in the next page: the "
                 "§5.4.6.1.4 lscbx case, where 'any portion of the entire "
                 "string' crossing the boundary traps regardless of the start "
                 "address — which an implementation that checks only the start "
                 "misses." % (span, "word-aligned" if aligned else "misaligned")),
        ))
        out.append(AddressCorner(
            name="span%d_starts_on_boundary" % span,
            offset=boundary,
            width=4,
            span=span,
            kind="span",
            why="%d-byte operand starting exactly on a page boundary." % span,
        ))
    return [c for c in out if _fits(window, c)]


def cache_block_corners(window: Window = DEFAULT_WINDOW) -> List[AddressCorner]:
    """dcbz's 32-byte sector corners.

    Bug class: ``dcbz`` derives its target by masking the EA down to a 32-byte
    sector (``pa & 0xFFFFFFE0`` in ``ppc_insts_cache.sail``) and zeroes the
    whole sector, so an unaligned EA must still zero the *containing* sector and
    must not touch the neighbouring one.  An implementation that zeroes 32 bytes
    starting at the raw EA passes only the sector-aligned corner.
    """
    anchor = _anchor_page(window)
    out = [
        AddressCorner(
            name="dcbz_sector_aligned",
            offset=anchor + CACHE_SECTOR * 2,
            width=CACHE_SECTOR,
            kind="cache",
            why="EA exactly on a 32-byte sector boundary: the baseline case.",
        ),
        AddressCorner(
            name="dcbz_sector_mid",
            offset=anchor + CACHE_SECTOR * 2 + CACHE_SECTOR // 2,
            width=CACHE_SECTOR,
            kind="cache",
            why=("EA in the middle of a sector: the *containing* sector must be "
                 "zeroed, so the write starts BELOW the EA."),
        ),
        AddressCorner(
            name="dcbz_sector_last_byte",
            offset=anchor + CACHE_SECTOR * 3 - 1,
            width=CACHE_SECTOR,
            kind="cache",
            why=("EA on the last byte of a sector: the neighbouring sector must "
                 "be left alone."),
        ),
        AddressCorner(
            name="dcbz_page_first_sector",
            offset=PAGE_SIZE,
            width=CACHE_SECTOR,
            kind="cache",
            why="First sector of a page: sector masking must not leave the page.",
        ),
        AddressCorner(
            name="dcbz_page_last_sector",
            offset=2 * PAGE_SIZE - CACHE_SECTOR,
            width=CACHE_SECTOR,
            kind="cache",
            why="Last sector of a page: the mask must not reach into the next page.",
        ),
    ]
    # dcbz masks the EA down to the containing sector, so the *whole* sector on
    # either side of the EA must be inside the window, not just the EA itself.
    return [c for c in out
            if _fits(window, c)
            and window.contains(window.base + (c.offset & ~(CACHE_SECTOR - 1)),
                                CACHE_SECTOR)]


def code_corners(window: Window = DEFAULT_WINDOW) -> List[AddressCorner]:
    """Placements for ``cia`` — the instruction bytes themselves.

    D1 in ``docs/DECISIONS.md`` places the opcode in memory at ``cia`` and runs
    the real fetch path, and the test-memory-window rules in spec/FORMAT.md requires the instruction bytes to be
    placeable inside the window because real hardware fetches them.  So ``cia``
    is an address corner like any other, and these are its cases: an aligned
    instruction never crosses a page, but it can sit at the last word of a page
    (where the *next* instruction's fetch crosses) or at the very end of the
    window (where NIA leaves the window — a vector generator must notice).
    """
    out = [
        AddressCorner(
            name="cia_window_start",
            offset=0,
            width=4,
            kind="code",
            why="First instruction slot in the window.",
        ),
        AddressCorner(
            name="cia_page_last_word",
            offset=PAGE_SIZE - 4,
            width=4,
            kind="code",
            why=("Last word of a page: NIA = CIA + 4 lands in the next page, so "
                 "the sequential-fetch path crosses a page boundary."),
        ),
        AddressCorner(
            name="cia_page_first_word",
            offset=PAGE_SIZE,
            width=4,
            kind="code",
            why=("First word of a page: the instruction the previous corner's "
                 "NIA points at, and the placement a fetch-side page fault "
                 "would use in the mmu/ family."),
        ),
        AddressCorner(
            name="cia_window_last_word",
            offset=window.size - 4,
            width=4,
            kind="code",
            why=("Last instruction slot in the window: NIA leaves the window, so "
                 "a generator must either place the vector elsewhere or accept "
                 "that the *next* fetch is out of scope (single-step vectors "
                 "never perform it)."),
        ),
    ]
    return [c for c in out if _fits(window, c)]


def all_corners(window: Window = DEFAULT_WINDOW) -> List[AddressCorner]:
    """Every corner this module defines for ``window``, validated."""
    out: List[AddressCorner] = []
    for gen in (alignment_corners, page_crossing_corners, window_edge_corners,
                segment_boundary_corners, string_span_corners, cache_block_corners,
                code_corners):
        out.extend(gen(window))
    for c in out:
        window.resolve(c)          # raises if any corner escapes
    return out


def corners_by_kind(window: Window = DEFAULT_WINDOW) -> Dict[str, List[AddressCorner]]:
    """``all_corners`` grouped by ``kind``."""
    out: Dict[str, List[AddressCorner]] = {}
    for c in all_corners(window):
        out.setdefault(c.kind, []).append(c)
    return out


def resolved(window: Window = DEFAULT_WINDOW) -> Iterator[Tuple[AddressCorner, int]]:
    """Yield ``(corner, absolute address)`` for every corner in ``window``."""
    for c in all_corners(window):
        yield c, window.resolve(c)


def base_displacement(target: int, window: Window = DEFAULT_WINDOW,
                      base_reg_value: Optional[int] = None) -> Tuple[int, int]:
    """Split an absolute target into a (rA value, signed 16-bit D) pair.

    D-form loads and stores compute ``EA = (rA|0) + EXTS(D)``.  The generator
    needs both halves, and both must be chosen so the *base register value* is
    itself sensible — a base far outside the window with a large negative
    displacement would technically work but makes a hardware runner's failure
    reports unreadable.  By default the base is the window base and the
    displacement is the offset, which keeps both inside the window whenever the
    window is at most 32 KiB; for a larger window the base is moved to the
    midpoint so that D stays in range.

    Returns ``(base_value, d)`` with ``-0x8000 <= d <= 0x7FFF``.
    """
    if base_reg_value is None:
        base_reg_value = window.base if window.size <= 0x8000 else window.base + window.size // 2
    d = target - base_reg_value
    if not -0x8000 <= d <= 0x7FFF:
        raise AddressOutOfWindow(
            "displacement 0x%X from base 0x%08X to 0x%08X does not fit in 16 signed bits"
            % (d, base_reg_value, target))
    window.check(target, 1, "base_displacement target")
    return base_reg_value, d & 0xFFFF


def summary(window: Window = DEFAULT_WINDOW) -> Dict[str, int]:
    """``{kind: count}`` for the corners defined over ``window``."""
    return {k: len(v) for k, v in corners_by_kind(window).items()}
