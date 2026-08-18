"""Tests for the functional coverage bin registry."""

import sys as _sys
from pathlib import Path as _Path
# Make the suite runnable from anywhere, not only from generator/:
# these modules are imported bare (`from values import ...`), so the
# generator directory has to be on sys.path.
_sys.path.insert(0, str(_Path(__file__).resolve().parents[2]))

import unittest

from values import bins


class TestGroups(unittest.TestCase):

    def test_every_group_produces_bins(self):
        for g in bins.GROUPS:
            self.assertGreater(len(g.bins()), 0, g.name)

    def test_every_group_has_a_rationale(self):
        for g in bins.GROUPS:
            self.assertGreater(len(g.why), 80,
                               "%s: a bin group must justify itself" % g.name)

    def test_bin_ids_are_unique(self):
        ids = [b.id for g in bins.GROUPS for b in g.bins()]
        self.assertEqual(len(ids), len(set(ids)))

    def test_the_four_required_cross_products_exist(self):
        """the boundary-value rationale names these four minimum groups."""
        names = {g.name for g in bins.GROUPS}
        self.assertIn("fp_round_class_enable", names)   # rounding x class x enables
        self.assertIn("int_rc_oe", names)               # Rc/OE x sign/zero/overflow
        self.assertIn("int_flags", names)               # carry x overflow x SO
        self.assertIn("mem_width_align", names)         # width x alignment x endian

    def test_impossible_fp_combinations_are_excluded(self):
        reg = bins.default_registry()
        for b in reg.bins("fp_round_class_enable"):
            axes = b.as_dict()
            if axes["result_class"] == "scaled":
                self.assertIn(axes["enables"], ("oe", "ue", "all_enabled"))
                self.assertIn(axes["exception"], ("ox", "ux"))
            if axes["result_class"] == "max_finite":
                self.assertNotIn(axes["enables"], ("oe", "all_enabled"))

    def test_int_flags_is_the_full_cross_product(self):
        reg = bins.default_registry()
        self.assertEqual(len(reg.bins("int_flags")), 2 ** 4)

    def test_divwu_has_no_quotient_overflow_bin(self):
        reg = bins.default_registry()
        for b in reg.bins("divide_outcomes"):
            axes = b.as_dict()
            if axes["insn"] == "divwu":
                self.assertNotEqual(axes["outcome"], "quotient_overflow")


class TestRegistryAPI(unittest.TestCase):

    def setUp(self):
        self.reg = bins.default_registry()

    def test_bins_and_unfilled_start_equal(self):
        self.assertEqual(len(self.reg.bins()), len(self.reg.unfilled()))
        self.assertEqual(self.reg.filled(), [])

    def test_mark_filled_moves_a_bin(self):
        target = self.reg.bins("int_flags")[0]
        self.reg.mark_filled(target.id, "add.0001")
        self.assertNotIn(target, self.reg.unfilled())
        self.assertIn(target, self.reg.filled())
        self.assertEqual(self.reg.vectors_for(target.id), ["add.0001"])

    def test_mark_filled_accumulates(self):
        target = self.reg.bins("int_flags")[0]
        self.reg.mark_filled(target.id, "v1")
        self.reg.mark_filled(target.id, "v2")
        self.assertEqual(self.reg.fill_count(target.id), 2)

    def test_unknown_bin_is_an_error(self):
        with self.assertRaises(KeyError):
            self.reg.mark_filled("no/such/bin", "v1")

    def test_match_finds_the_right_bin(self):
        ids = self.reg.match(group="int_flags", ca_in=0, ca_out=1, ov=0, so_in=1)
        self.assertEqual(len(ids), 1)
        got = [b for b in self.reg.bins() if b.id == ids[0]][0]
        self.assertEqual(got.as_dict(),
                         {"ca_in": 0, "ca_out": 1, "ov": 0, "so_in": 1})

    def test_partial_match_returns_several(self):
        ids = self.reg.match(group="int_flags", ov=1)
        self.assertEqual(len(ids), 8)

    def test_report_adds_up(self):
        for b in self.reg.bins("int_flags")[:3]:
            self.reg.mark_filled(b.id, "v")
        r = self.reg.report()
        self.assertEqual(r["int_flags"]["filled"], 3)
        self.assertEqual(r["int_flags"]["unfilled"],
                         r["int_flags"]["total"] - 3)
        self.assertEqual(r["TOTAL"]["total"], len(self.reg.bins()))

    def test_format_report_mentions_every_group(self):
        text = self.reg.format_report()
        for g in bins.GROUPS:
            self.assertIn(g.name, text)

    def test_json_round_trip(self):
        target = self.reg.bins("mem_width_align")[0]
        self.reg.mark_filled(target.id, "lwz.0007")
        blob = self.reg.to_json()
        fresh = bins.default_registry()
        fresh.load_json(blob)
        self.assertEqual(fresh.vectors_for(target.id), ["lwz.0007"])
        self.assertEqual(len(fresh.unfilled()), len(self.reg.unfilled()))

    def test_load_json_ignores_stale_bins(self):
        fresh = bins.default_registry()
        fresh.load_json({"fills": {"gone/away": ["v1"]}})
        self.assertEqual(len(fresh.filled()), 0)

    def test_duplicate_group_is_rejected(self):
        with self.assertRaises(ValueError):
            self.reg.add_group(bins.INT_FLAGS)

    def test_summary_totals(self):
        s = bins.summary()
        self.assertEqual(s["TOTAL"], sum(v for k, v in s.items() if k != "TOTAL"))
        self.assertEqual(s["TOTAL"], len(self.reg.bins()))


if __name__ == "__main__":
    unittest.main()
