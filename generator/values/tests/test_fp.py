"""Tests for the floating-point operand library.

Two kinds of check:

1. **Fidelity to TestFloat** — the extracted tables have the sizes TestFloat's
   own ``enum`` declares, and the reimplemented sequences enumerate them in
   TestFloat's order.
2. **Truth of the claims** — every directed hard case says something specific
   about itself ("this is an exact tie", "this result is subnormal", "this
   overflows"), and each of those statements is verified here by exact rational
   arithmetic.  A case whose claim is wrong is a case that would silently test
   nothing.
"""

import sys as _sys
from pathlib import Path as _Path
# Make the suite runnable from anywhere, not only from generator/:
# these modules are imported bare (`from values import ...`), so the
# generator directory has to be on sys.path.
_sys.path.insert(0, str(_Path(__file__).resolve().parents[2]))

import unittest
from fractions import Fraction

from values import fp
from values import testfloat_tables as tf


class TestTablesMatchTestFloat(unittest.TestCase):
    """The counts TestFloat declares in its own ``enum`` blocks."""

    def test_f32_table_sizes(self):
        self.assertEqual(len(tf.F32_QIN), 22)     # f32NumQIn
        self.assertEqual(len(tf.F32_QOUT), 50)    # f32NumQOut
        self.assertEqual(len(tf.F32_P1), 4)       # f32NumP1
        self.assertEqual(len(tf.F32_P2), 88)      # f32NumP2
        self.assertEqual(len(tf.F32_QINFWEIGHTMASKS), 7)
        self.assertEqual(len(tf.F32_QINFWEIGHTOFFSETS), 7)

    def test_f64_table_sizes(self):
        self.assertEqual(len(tf.F64_QIN), 22)     # f64NumQIn
        self.assertEqual(len(tf.F64_QOUT), 64)    # f64NumQOut
        self.assertEqual(len(tf.F64_P1), 4)       # f64NumP1
        self.assertEqual(len(tf.F64_P2), 204)     # f64NumP2
        self.assertEqual(len(tf.F64_QINFWEIGHTMASKS), 10)
        self.assertEqual(len(tf.F64_QINFWEIGHTOFFSETS), 10)

    def test_tables_are_in_range(self):
        for name, table, width in (("f32", tf.F32_QIN, 32), ("f64", tf.F64_QIN, 64)):
            for v in table:
                self.assertTrue(0 <= v < (1 << width), "%s: 0x%X" % (name, v))

    def test_p1_is_the_four_significand_extremes(self):
        self.assertEqual(tf.F64_P1[0], 0)
        self.assertEqual(tf.F64_P1[1], 1)
        self.assertEqual(tf.F64_P1[2], fp.F64.frac_mask)
        self.assertEqual(tf.F64_P1[3], fp.F64.frac_mask - 1)
        self.assertEqual(tf.F32_P1[2], fp.F32.frac_mask)

    def test_qin_is_sign_symmetric(self):
        """TestFloat's QIn is 11 positive patterns mirrored by sign."""
        half = len(tf.F64_QIN) // 2
        for i in range(half):
            self.assertEqual(tf.F64_QIN[i] | fp.F64.sign_bit, tf.F64_QIN[i + half])


class TestSequences(unittest.TestCase):

    def test_qin_p1_length_and_order(self):
        seq = list(fp.qin_p1(fp.F64))
        self.assertEqual(len(seq), 22 * 4)
        self.assertEqual(seq[0], tf.F64_QIN[0] | tf.F64_P1[0])
        self.assertEqual(seq[1], tf.F64_QIN[0] | tf.F64_P1[1])
        self.assertEqual(seq[4], tf.F64_QIN[1] | tf.F64_P1[0])

    def test_qout_p2_length(self):
        self.assertEqual(len(list(fp.qout_p2(fp.F64))), 64 * 204)
        self.assertEqual(len(list(fp.qout_p2(fp.F32))), 50 * 88)

    def test_case_streams_are_deterministic_for_a_seed(self):
        a = list(fp.cases_ab(fp.F64, level=1, seed=7, limit=200))
        b = list(fp.cases_ab(fp.F64, level=1, seed=7, limit=200))
        self.assertEqual(a, b)

    def test_ab_level1_emits_the_enumerated_pair_every_sixth_case(self):
        pairs = list(fp.cases_ab(fp.F64, level=1, seed=1, limit=12))
        first_a = next(iter(fp.qin_p1(fp.F64)))
        self.assertEqual(pairs[5][0], first_a)
        self.assertEqual(pairs[5][1], first_a)

    def test_abc_emits_nine_subcases_per_triple(self):
        triples = list(fp.cases_abc(fp.F64, level=1, seed=1, limit=9))
        self.assertEqual(len(triples), 9)
        first = next(iter(fp.qin_p1(fp.F64)))
        self.assertEqual(triples[8], (first, first, first))

    def test_random_values_stay_in_the_format(self):
        rng = fp._Rng(3)
        for _ in range(500):
            for fmt in (fp.F32, fp.F64):
                v = fp.random_value(fmt, rng)
                self.assertTrue(0 <= v < (1 << fmt.width))

    def test_fma_operand_order_is_documented(self):
        m = fp.fma_operand_order(1, 2, 3)
        self.assertEqual(m, {"fra": 1, "frc": 2, "frb": 3})


class TestClassifier(unittest.TestCase):
    """The classifier, and the claim that each canonical operand is its class."""

    def test_canonical_encodings_classify_as_claimed(self):
        for fmt in (fp.F32, fp.F64):
            cases = (
                (fmt.zero(0), fp.FpClass.ZERO),
                (fmt.zero(1), fp.FpClass.ZERO),
                (fmt.min_subnormal(), fp.FpClass.SUBNORMAL),
                (fmt.max_subnormal(), fp.FpClass.SUBNORMAL),
                (fmt.min_normal(), fp.FpClass.NORMAL),
                (fmt.max_normal(), fp.FpClass.NORMAL),
                (fmt.one(), fp.FpClass.NORMAL),
                (fmt.infinity(0), fp.FpClass.INFINITY),
                (fmt.infinity(1), fp.FpClass.INFINITY),
                (fmt.default_qnan(), fp.FpClass.QNAN),
                (fmt.qnan(payload=3), fp.FpClass.QNAN),
                (fmt.snan(payload=1), fp.FpClass.SNAN),
            )
            for bits, expected in cases:
                self.assertIs(fp.classify(bits, fmt), expected,
                              "%s 0x%X" % (fmt.name, bits))

    def test_classifier_agrees_with_a_field_derivation_over_the_whole_qin_set(self):
        for fmt in (fp.F32, fp.F64):
            for bits in fp.qin_p1(fmt):
                _, exp, frac = fmt.decode(bits)
                if exp == 0:
                    expected = fp.FpClass.ZERO if frac == 0 else fp.FpClass.SUBNORMAL
                elif exp == fmt.exp_mask:
                    if frac == 0:
                        expected = fp.FpClass.INFINITY
                    elif frac & fmt.quiet_bit:
                        expected = fp.FpClass.QNAN
                    else:
                        expected = fp.FpClass.SNAN
                else:
                    expected = fp.FpClass.NORMAL
                self.assertIs(fp.classify(bits, fmt), expected)

    def test_testfloat_operands_include_every_class(self):
        """TestFloat's QIn x P1 set covers all six classes in both formats."""
        for fmt in (fp.F32, fp.F64):
            seen = {fp.classify(b, fmt) for b in fp.qin_p1(fmt)}
            self.assertEqual(seen, set(fp.FpClass), "%s misses a class" % fmt.name)

    def test_signaling_nan_needs_a_payload(self):
        with self.assertRaises(ValueError):
            fp.F64.snan(payload=0)

    def test_exact_value_rejects_non_finite(self):
        with self.assertRaises(ValueError):
            fp.exact_value(fp.F64.infinity(), fp.F64)


class TestExactArithmetic(unittest.TestCase):

    def test_pack_exact_round_trips_the_qin_set(self):
        for fmt in (fp.F32, fp.F64):
            for bits in fp.qin_p1(fmt):
                if not fp.is_finite(bits, fmt):
                    continue
                if fp.classify(bits, fmt) is fp.FpClass.ZERO:
                    continue        # Fraction has no signed zero, by design
                self.assertEqual(fp.pack_exact(fp.exact_value(bits, fmt), fmt), bits)

    def test_pack_exact_rejects_an_inexact_value(self):
        with self.assertRaises(ValueError):
            fp.pack_exact(Fraction(1, 3), fp.F64)

    def test_round_exact_matches_python_floats_for_nearest(self):
        """Python's float arithmetic is IEEE double, round-to-nearest-even."""
        rng = fp._Rng(11)
        checked = 0
        for _ in range(400):
            a = fp.random_value(fp.F64, rng)
            b = fp.random_value(fp.F64, rng)
            if not (fp.is_finite(a, fp.F64) and fp.is_finite(b, fp.F64)):
                continue
            exact = fp.exact_value(a, fp.F64) + fp.exact_value(b, fp.F64)
            r = fp.round_exact(exact, fp.F64, fp.RN_NEAREST)
            if r.overflow:
                continue
            import struct
            fa = struct.unpack(">d", a.to_bytes(8, "big"))[0]
            fb = struct.unpack(">d", b.to_bytes(8, "big"))[0]
            expected = fa + fb
            got = fp.pack_exact(r.value, fp.F64)
            self.assertEqual(struct.unpack(">d", got.to_bytes(8, "big"))[0],
                             expected, "0x%016X + 0x%016X" % (a, b))
            checked += 1
        self.assertGreater(checked, 100, "not enough finite pairs to be meaningful")

    def test_tie_detection(self):
        one = Fraction(1)
        half_ulp = Fraction(1, 1 << 53)
        r = fp.round_exact(one + half_ulp, fp.F64, fp.RN_NEAREST)
        self.assertTrue(r.is_tie)
        self.assertEqual(r.value, one)              # ties to even

    def test_directed_modes_differ(self):
        v = Fraction(1) + Fraction(1, 1 << 60)
        up = fp.round_exact(v, fp.F64, fp.RN_UP).value
        down = fp.round_exact(v, fp.F64, fp.RN_DOWN).value
        zero = fp.round_exact(v, fp.F64, fp.RN_ZERO).value
        self.assertGreater(up, down)
        self.assertEqual(down, zero)                 # positive value


class TestSinglePrecisionGlue(unittest.TestCase):

    def test_single_to_double_round_trips(self):
        for bits in fp.qin_p1(fp.F32):
            wide = fp.single_to_double(bits)
            self.assertEqual(fp.double_to_single(wide), bits,
                             "0x%08X -> 0x%016X" % (bits, wide))

    def test_single_denormals_become_normal_doubles(self):
        d = fp.single_to_double(fp.F32.min_subnormal())
        self.assertIs(fp.classify(d, fp.F64), fp.FpClass.NORMAL)
        self.assertEqual(fp.exact_value(d, fp.F64), Fraction(1, 1 << 149))

    def test_single_representability_predicate(self):
        self.assertTrue(fp.is_single_representable(fp.single_to_double(fp.F32.one())))
        self.assertTrue(fp.is_single_representable(fp.F64.zero()))
        self.assertTrue(fp.is_single_representable(fp.F64.infinity()))
        # 1 + 2^-52 needs 53 bits: not a single.
        self.assertFalse(fp.is_single_representable(
            fp.pack_exact(Fraction(1) + Fraction(1, 1 << 52), fp.F64)))
        # 2^-200 is far below the single range.
        self.assertFalse(fp.is_single_representable(
            fp.pack_exact(Fraction(1, 1 << 200), fp.F64)))

    def test_widened_operand_set_is_all_single_representable(self):
        for v in fp.single_operands_as_doubles():
            self.assertTrue(fp.is_single_representable(v), "0x%016X" % v)


def _round_to_integer(value, rn):
    """Round a rational to an integer under an FPSCR[RN] encoding."""
    from math import floor
    fl = Fraction(floor(value))
    rem = value - fl
    if rem == 0:
        return int(fl)
    if rn == fp.RN_NEAREST:
        if rem > Fraction(1, 2):
            return int(fl) + 1
        if rem < Fraction(1, 2):
            return int(fl)
        return int(fl) if int(fl) % 2 == 0 else int(fl) + 1
    if rn == fp.RN_ZERO:
        return int(fl) + 1 if value < 0 else int(fl)
    if rn == fp.RN_UP:
        return int(fl) + 1
    return int(fl)


class TestHardCaseClaims(unittest.TestCase):
    """Every claim a directed case makes about itself, checked exactly."""

    def test_case_names_are_unique(self):
        names = [c.name for c in fp.HARD_CASES]
        self.assertEqual(len(names), len(set(names)))

    def test_every_case_has_a_rationale(self):
        for c in fp.HARD_CASES:
            self.assertGreater(len(c.why), 60, "%s: rationale too thin" % c.name)

    def test_operands_are_in_range(self):
        for c in fp.HARD_CASES:
            for o in c.operands:
                self.assertTrue(0 <= o < (1 << 64), c.name)

    def test_exact_tie_claims(self):
        for c in fp.HARD_CASES:
            if "exact_tie" not in c.claims:
                continue
            r = fp.analyze(c, fp.RN_NEAREST)
            self.assertIsNotNone(r, c.name)
            self.assertEqual(r.is_tie, c.claims["exact_tie"],
                             "%s: exact_tie claim is wrong" % c.name)

    def test_inexact_claims(self):
        for c in fp.HARD_CASES:
            if "inexact" not in c.claims:
                continue
            r = fp.analyze(c, fp.RN_NEAREST)
            self.assertEqual(r.inexact, c.claims["inexact"],
                             "%s: inexact claim is wrong" % c.name)

    def test_tiny_claims(self):
        for c in fp.HARD_CASES:
            if "tiny" not in c.claims:
                continue
            r = fp.analyze(c, fp.RN_NEAREST)
            self.assertEqual(r.tiny, c.claims["tiny"],
                             "%s: tiny claim is wrong" % c.name)

    def test_overflow_claims(self):
        for c in fp.HARD_CASES:
            if "overflow" not in c.claims:
                continue
            r = fp.analyze(c, fp.RN_NEAREST)
            self.assertEqual(r.overflow, c.claims["overflow"],
                             "%s: overflow claim is wrong" % c.name)

    def test_result_value_claims(self):
        for c in fp.HARD_CASES:
            if "result_exact_value" not in c.claims:
                continue
            r = fp.analyze(c, fp.RN_NEAREST)
            self.assertEqual(r.value, c.claims["result_exact_value"],
                             "%s: result value claim is wrong" % c.name)

    def test_result_class_claims(self):
        for c in fp.HARD_CASES:
            if "result_class" not in c.claims:
                continue
            r = fp.analyze(c, fp.RN_NEAREST)
            got = fp.result_class(r.value, c.format).value
            self.assertEqual(got, c.claims["result_class"],
                             "%s: result class claim is wrong" % c.name)

    def test_double_rounding_cases_really_differ_under_double_rounding(self):
        """The whole point of these cases: one rounding != two roundings.

        There are two ways an implementation rounds twice where the
        architecture rounds once — rounding the multiply-add's PRODUCT into a
        double before the addition (§2.5.1.1 forbids it), and rounding the
        final result into a double before rounding it to single (§2.5.5).  A
        case earns its claim by defeating at least one of them.
        """
        for c in fp.HARD_CASES:
            if not c.claims.get("differs_from_double_rounding"):
                continue
            exact = fp.exact_result(c)
            once = fp.round_exact(exact, c.format, fp.RN_NEAREST).value

            # (a) product rounded to double before the addition
            a, cc, b = (fp.exact_value(o, fp.F64) for o in c.operands)
            product = fp.round_exact(a * cc, fp.F64, fp.RN_NEAREST).value
            naive_product = fp.round_exact(product + b, c.format,
                                           fp.RN_NEAREST).value
            # (b) exact result rounded to double, then to the target format
            naive_sum = fp.round_exact(
                fp.round_exact(exact, fp.F64, fp.RN_NEAREST).value,
                c.format, fp.RN_NEAREST).value

            self.assertTrue(once != naive_product or once != naive_sum,
                            "%s does NOT distinguish double rounding" % c.name)

    def test_integer_conversion_claims(self):
        for c in fp.HARD_CASES:
            claim = c.claims.get("integer_result")
            if claim is None:
                continue
            value = fp.exact_value(c.operands[0], fp.F64)
            for rn, expected in claim.items():
                got = _round_to_integer(value, rn)
                if expected is None:                  # claimed out of range
                    self.assertFalse(-(2 ** 31) <= got <= 2 ** 31 - 1,
                                     "%s rn=%d: expected out of range" % (c.name, rn))
                else:
                    self.assertEqual(got, expected,
                                     "%s rn=%d" % (c.name, rn))

    def test_compare_claims(self):
        for c in fp.HARD_CASES:
            claim = c.claims.get("compare")
            if claim is None or c.op not in ("fcmpu", "fcmpo"):
                continue
            a, b = c.operands
            if fp.is_nan(a, fp.F64) or fp.is_nan(b, fp.F64):
                self.assertEqual(claim, "un", c.name)
                continue
            va = fp.exact_value(a, fp.F64) if fp.is_finite(a, fp.F64) else None
            vb = fp.exact_value(b, fp.F64) if fp.is_finite(b, fp.F64) else None
            if va is None or vb is None:              # infinities
                sa = -1 if fp.sign_of(a, fp.F64) else 1
                sb = -1 if fp.sign_of(b, fp.F64) else 1
                expected = "lt" if sa < sb else "gt" if sa > sb else "eq"
            else:
                expected = "lt" if va < vb else "gt" if va > vb else "eq"
            self.assertEqual(claim, expected, c.name)

    def test_single_precision_cases_use_representable_operands(self):
        """§2.5.5: a single-precision instruction with a non-single operand is
        UNDEFINED, so no *normative* single-precision case may contain one.
        frsp is exempt — converting a double is what it is for."""
        for c in fp.HARD_CASES:
            if not c.single or c.op in ("frsp",):
                continue
            for o in c.operands:
                self.assertTrue(fp.is_single_representable(o),
                                "%s: operand 0x%016X is not a single" % (c.name, o))

    def test_special_cases_carry_an_exception_claim(self):
        for c in fp.HARD_CASES:
            if fp.exact_result(c) is None and c.op not in ("fcmpu", "fcmpo"):
                self.assertTrue(
                    set(c.claims) & {"invalid", "zero_divide", "nan_propagation",
                                     "result_class", "integer_result"},
                    "%s has non-finite operands but claims nothing" % c.name)


class TestSettings(unittest.TestCase):

    def test_four_rounding_modes(self):
        self.assertEqual(len(fp.ROUNDING_MODES), 4)
        self.assertEqual(set(fp.ROUNDING_MODES), {0, 1, 2, 3})

    def test_enable_settings_only_use_601_bits(self):
        for _name, enables, why in fp.ENABLE_SETTINGS:
            self.assertEqual(set(enables), set(fp.ENABLE_BITS))
            self.assertGreater(len(why), 40)
        # VXSOFT/VXSQRT are not implemented on the 601 and must never appear.
        for _name, enables, _why in fp.ENABLE_SETTINGS:
            self.assertNotIn("vxsoft", enables)
            self.assertNotIn("vxsqrt", enables)

    def test_fpscr_settings_cross_product(self):
        settings = list(fp.fpscr_settings())
        self.assertEqual(len(settings), 4 * len(fp.ENABLE_SETTINGS))

    def test_summary_reports_real_counts(self):
        s = fp.summary()
        self.assertEqual(s["testfloat_f64_qin_p1"], 88)
        self.assertEqual(s["hard_cases"], len(fp.HARD_CASES))


if __name__ == "__main__":
    unittest.main()
