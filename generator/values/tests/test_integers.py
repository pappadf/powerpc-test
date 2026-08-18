"""Tests for the integer boundary-value library."""

import sys as _sys
from pathlib import Path as _Path
# Make the suite runnable from anywhere, not only from generator/:
# these modules are imported bare (`from values import ...`), so the
# generator directory has to be on sys.path.
_sys.path.insert(0, str(_Path(__file__).resolve().parents[2]))

import unittest

from values import integers as I


class TestScalarSets(unittest.TestCase):

    def test_documented_corners_are_present(self):
        """the boundary-value rationale names these explicitly; they must all be in the pool."""
        for v in (0x00000000, 0x00000001, 0x7FFFFFFF, 0x80000000, 0xFFFFFFFF):
            self.assertIn(v, I.GENERAL_POOL, "missing documented corner 0x%08X" % v)

    def test_walking_ones_covers_every_bit_position(self):
        self.assertEqual(len(I.WALKING_ONES), 32)
        self.assertEqual(set(I.WALKING_ONES), {1 << i for i in range(32)})

    def test_walking_zeros_is_the_complement(self):
        self.assertEqual(len(I.WALKING_ZEROS), 32)
        for v in I.WALKING_ZEROS:
            self.assertEqual(bin(v).count("1"), 31)

    def test_shift_amounts_include_the_three_discontinuities(self):
        for n in (0, 31, 32, 63):
            self.assertIn(n, I.SHIFT_AMOUNTS.values)

    def test_shift_count_registers_ignore_bits_above_five(self):
        """Every documented rB value must decode to one of the intended counts."""
        for v in I.SHIFT_COUNT_REGISTERS:
            count = v & 0x3F
            self.assertIn(count, (0, 31, 32, 63, 0x20),
                          "rB 0x%08X decodes to an undocumented count %d" % (v, count))

    def test_xer_bits_go_both_ways(self):
        for s in (I.XER_CA, I.XER_SO, I.XER_OV):
            self.assertEqual(set(s.values), {0, 1})

    def test_every_value_is_a_32_bit_word(self):
        for s in I.SCALAR_SETS.values():
            for v in s:
                self.assertTrue(0 <= v <= I.MASK32, "%s: 0x%X" % (s.name, v))

    def test_every_set_has_a_rationale(self):
        for s in list(I.SCALAR_SETS.values()) + list(I.TUPLE_SETS.values()):
            self.assertGreater(len(s.why), 40,
                               "%s: rationale too thin to be useful" % s.name)

    def test_out_of_range_value_is_rejected(self):
        with self.assertRaises(ValueError):
            I.ScalarSet("bad", "why " * 20, (1 << 32,))

    def test_mq_corners_exist_for_the_power_ops(self):
        self.assertIn(0, I.MQ_CORNERS.values)
        self.assertIn(0xFFFFFFFF, I.MQ_CORNERS.values)

    def test_union_deduplicates_and_preserves_order(self):
        u = I.union("extremes", "sign_boundary")
        self.assertEqual(len(u), len(set(u)))
        self.assertEqual(u[0], I.EXTREMES.values[0])


class TestSignedness(unittest.TestCase):

    def test_signed32_round_trip(self):
        for v in I.GENERAL_POOL:
            self.assertEqual(I.unsigned32(I.signed32(v)), v)

    def test_signed32_boundary(self):
        self.assertEqual(I.signed32(0x7FFFFFFF), 2147483647)
        self.assertEqual(I.signed32(0x80000000), -2147483648)
        self.assertEqual(I.signed32(0xFFFFFFFF), -1)


def _add_with_carry(a, b, cin):
    """The model's add_with_carry, in Python, for checking the carry corners."""
    s = (a & I.MASK32) + (b & I.MASK32) + cin
    res = s & I.MASK32
    ca = (s >> 32) & 1
    ov = int(((a >> 31) & 1) == ((b >> 31) & 1) and ((a >> 31) & 1) != ((res >> 31) & 1))
    return res, ca, ov


class TestCarryCorners(unittest.TestCase):

    def test_all_four_carry_overflow_combinations_are_covered(self):
        seen = set()
        for a, b, cin in I.CARRY_ACROSS_BIT31:
            _, ca, ov = _add_with_carry(a, b, cin)
            seen.add((ca, ov))
        self.assertEqual(seen, {(0, 0), (0, 1), (1, 0), (1, 1)},
                         "carry corners must reach every (CA, OV) combination")

    def test_carry_in_matters_for_at_least_one_pair(self):
        """A carry-in-only carry-out is the corner adde/addze exist to test."""
        found = False
        for a, b, cin in I.CARRY_ACROSS_BIT31:
            if cin == 1:
                _, ca0, _ = _add_with_carry(a, b, 0)
                _, ca1, _ = _add_with_carry(a, b, 1)
                if ca0 != ca1:
                    found = True
        self.assertTrue(found)

    def test_notes_match_tuples(self):
        self.assertEqual(len(I.CARRY_ACROSS_BIT31.notes), len(I.CARRY_ACROSS_BIT31))

    def test_carry_into_bit31_without_carry_out_is_present(self):
        """The exact case the boundary-value rationale names: overflow without carry."""
        hits = [t for t in I.CARRY_ACROSS_BIT31
                if _add_with_carry(*t)[1] == 0 and _add_with_carry(*t)[2] == 1]
        self.assertTrue(hits)


class TestTupleSets(unittest.TestCase):

    def test_arity_is_enforced(self):
        with self.assertRaises(ValueError):
            I.TupleSet("bad", "why " * 20, ("a", "b"), ((1, 2, 3),))

    def test_as_dicts(self):
        d = next(I.MASK_FIELDS.as_dicts())
        self.assertEqual(set(d), {"mb", "me"})

    def test_divide_sets_contain_the_undefined_cases(self):
        signed = set(I.DIVIDE_SIGNED.tuples)
        self.assertIn((0x80000000, 0xFFFFFFFF), signed, "divw overflow case missing")
        self.assertTrue(any(b == 0 for _, b in signed), "divw by zero missing")
        self.assertTrue(any(b == 0 for _, b in I.DIVIDE_UNSIGNED.tuples))

    def test_divide_signed_covers_all_four_sign_combinations(self):
        combos = set()
        for a, b in I.DIVIDE_SIGNED:
            if b == 0:
                continue
            combos.add((I.signed32(a) < 0, I.signed32(b) < 0))
        self.assertEqual(combos, {(False, False), (False, True),
                                  (True, False), (True, True)})

    def test_compare_pairs_actually_disagree(self):
        disagree = 0
        for a, b in I.COMPARE_SIGNEDNESS:
            sa, sb = I.signed32(a), I.signed32(b)
            if (sa < sb) != (a < b) or (sa > sb) != (a > b):
                disagree += 1
        self.assertGreaterEqual(disagree, 4,
                                "the point of this set is signed/unsigned disagreement")

    def test_mask_fields_include_the_wrap_cases(self):
        pairs = set(I.MASK_FIELDS.tuples)
        self.assertIn((1, 0), pairs, "MB = ME + 1 (all ones) missing")
        self.assertTrue(any(mb > me for mb, me in pairs), "no wrapping mask")

    def test_multiply_corners_straddle_the_word_boundary(self):
        straddles = 0
        for a, b in I.MULTIPLY_CORNERS:
            prod = I.signed32(a) * I.signed32(b)
            if not -2 ** 31 <= prod <= 2 ** 31 - 1:
                straddles += 1
        self.assertGreaterEqual(straddles, 4)

    def test_sra_carry_covers_both_carry_outcomes_for_negatives(self):
        outcomes = set()
        for value, shift in I.SRA_CARRY:
            neg = bool(value & I.SIGN_BIT)
            if shift >= 32:
                lost = value != 0
            else:
                lost = (value & ((1 << shift) - 1)) != 0
            outcomes.add((neg, bool(neg and lost)))
        self.assertIn((True, True), outcomes)
        self.assertIn((True, False), outcomes)
        self.assertIn((False, False), outcomes)


class TestHelpers(unittest.TestCase):

    def test_cross(self):
        got = list(I.cross((1, 2), (3, 4)))
        self.assertEqual(got, [(1, 3), (1, 4), (2, 3), (2, 4)])

    def test_cross_of_nothing(self):
        self.assertEqual(list(I.cross()), [])

    def test_lookup_errors_are_helpful(self):
        with self.assertRaises(KeyError):
            I.scalar_set("nope")
        with self.assertRaises(KeyError):
            I.tuple_set("nope")

    def test_summary_covers_every_set(self):
        s = I.summary()
        self.assertEqual(len(s), len(I.SCALAR_SETS) + len(I.TUPLE_SETS))


if __name__ == "__main__":
    unittest.main()
