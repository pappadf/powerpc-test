"""Tests for the window-relative address library.

The two invariants that matter are safety properties, so they are checked over
*every* corner in *several* windows — including a window placed just above the
reserved exception-vector range, where an off-by-one would show up immediately.
"""

import sys as _sys
from pathlib import Path as _Path
# Make the suite runnable from anywhere, not only from generator/:
# these modules are imported bare (`from values import ...`), so the
# generator directory has to be on sys.path.
_sys.path.insert(0, str(_Path(__file__).resolve().parents[2]))

import unittest

from values import addresses as A

WINDOWS = (
    A.DEFAULT_WINDOW,                       # the D7 default: 64 KiB at 1 MiB
    A.Window(base=0x00003000, size=0x8000),  # abutting the reserved range
    A.Window(base=0x00200000, size=0x2000),  # two pages only
    A.Window(base=0x0FFF8000, size=0x10000),  # straddling a 256 MiB segment boundary
    A.Window(base=0x00100000, size=0x1000),  # a single page
)


class TestWindowInvariants(unittest.TestCase):

    def test_default_window_matches_decisions_d7(self):
        self.assertEqual(A.DEFAULT_WINDOW.base, 0x00100000)
        self.assertEqual(A.DEFAULT_WINDOW.size, 0x00010000)
        self.assertEqual(A.DEFAULT_WINDOW.pages, 16)

    def test_every_corner_stays_inside_every_window(self):
        for w in WINDOWS:
            for corner in A.all_corners(w):
                addr = w.resolve(corner)
                self.assertTrue(w.contains(addr, corner.nbytes),
                                "%s escaped %r" % (corner.name, w))

    def test_no_corner_touches_the_reserved_vector_page(self):
        for w in WINDOWS:
            for corner in A.all_corners(w):
                addr = w.resolve(corner)
                last = addr + corner.nbytes - 1
                self.assertFalse(addr <= A.RESERVED_END and last >= A.RESERVED_START,
                                 "%s reaches the reserved range" % corner.name)

    def test_check_rejects_an_address_past_the_end(self):
        w = A.DEFAULT_WINDOW
        with self.assertRaises(A.AddressOutOfWindow):
            w.check(w.end - 4, 8)

    def test_check_rejects_the_reserved_page(self):
        w = A.Window(base=0x00000000, size=0x10000)   # deliberately illegal placement
        with self.assertRaises(A.AddressOutOfWindow):
            w.check(0x00000100, 4)

    def test_check_rejects_a_zero_length_access(self):
        with self.assertRaises(A.AddressOutOfWindow):
            A.DEFAULT_WINDOW.check(A.DEFAULT_WINDOW.base, 0)


class TestCorners(unittest.TestCase):

    def test_every_alignment_residue_is_covered_for_every_width(self):
        by_width = {}
        for c in A.alignment_corners():
            by_width.setdefault(c.width, set()).add(c.misalignment)
        for w in A.ACCESS_WIDTHS:
            self.assertEqual(by_width[w], set(range(w)),
                             "width %d misses a misalignment residue" % w)

    def test_page_crossings_really_cross(self):
        crossing = [c for c in A.page_crossing_corners()
                    if c.name.startswith("pagecross")]
        self.assertTrue(crossing)
        for c in crossing:
            self.assertTrue(c.crosses_page(), "%s does not cross a page" % c.name)

    def test_page_neighbours_do_not_cross(self):
        for c in A.page_crossing_corners():
            if c.name.startswith(("pagelast", "pagefirst")):
                self.assertFalse(c.crosses_page(),
                                 "%s must be the non-crossing neighbour" % c.name)

    def test_window_edges_are_exactly_at_the_edges(self):
        w = A.DEFAULT_WINDOW
        for c in A.window_edge_corners(w):
            addr = w.resolve(c)
            if c.name.startswith("window_start"):
                self.assertEqual(addr, w.base)
            else:
                self.assertEqual(addr + c.nbytes, w.end)

    def test_long_operands_cross_and_abut(self):
        names = {c.name: c for c in A.string_span_corners()}
        for span in (4, 5, 32, 128):
            crossing = names["span%d_crosses_page" % span]
            abutting = names["span%d_ends_on_boundary" % span]
            self.assertTrue(crossing.crosses_page())
            self.assertFalse(abutting.crosses_page())

    def test_code_corners_are_word_aligned(self):
        for c in A.code_corners():
            self.assertEqual(c.offset % 4, 0)
            self.assertEqual(c.width, 4)

    def test_default_window_has_no_segment_crossing(self):
        """Documented limitation: the default window contains no 256 MiB boundary."""
        for c in A.segment_boundary_corners():
            self.assertFalse(c.name.startswith("segcross"))
            self.assertIn("Closest approach", c.why)

    def test_a_straddling_window_does_produce_segment_crossings(self):
        w = A.Window(base=0x0FFF8000, size=0x10000)
        crossings = [c for c in A.segment_boundary_corners(w)
                     if c.name.startswith("segcross")]
        self.assertTrue(crossings, "a window over a segment boundary must cross it")
        for c in crossings:
            addr = w.resolve(c)
            self.assertNotEqual(addr // A.SEGMENT_SIZE,
                                (addr + c.nbytes - 1) // A.SEGMENT_SIZE)

    def test_dcbz_sectors_stay_within_the_window_after_masking(self):
        for w in WINDOWS:
            for c in A.cache_block_corners(w):
                sector = w.base + (c.offset & ~(A.CACHE_SECTOR - 1))
                self.assertTrue(w.contains(sector, A.CACHE_SECTOR),
                                "%s masks outside the window" % c.name)

    def test_every_corner_has_a_rationale(self):
        for c in A.all_corners():
            self.assertGreater(len(c.why), 30, "%s: rationale too thin" % c.name)

    def test_corner_names_are_unique(self):
        names = [c.name for c in A.all_corners()]
        self.assertEqual(len(names), len(set(names)))


class TestBaseDisplacement(unittest.TestCase):

    def test_split_round_trips(self):
        w = A.DEFAULT_WINDOW
        for c in A.all_corners(w):
            target = w.resolve(c)
            base, d = A.base_displacement(target, w)
            signed_d = d - 0x10000 if d & 0x8000 else d
            self.assertEqual(base + signed_d, target)

    def test_out_of_range_displacement_is_rejected(self):
        w = A.Window(base=0x00100000, size=0x10000)
        with self.assertRaises(A.AddressOutOfWindow):
            A.base_displacement(w.base + 0x9000, w, base_reg_value=w.base)


class TestSummary(unittest.TestCase):

    def test_summary_counts_every_kind(self):
        s = A.summary()
        for kind in ("alignment", "page-cross", "window-edge", "segment",
                     "span", "cache", "code"):
            self.assertIn(kind, s)
            self.assertGreater(s[kind], 0)


if __name__ == "__main__":
    unittest.main()
