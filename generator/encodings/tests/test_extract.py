"""Tests that the table is *regenerable* — the property that matters when the
submodule pointer moves.

These need the powerpc-sail submodule checked out (but not built, and not
Sail itself); they skip if it is absent.
"""

import json
import unittest

from generator.encodings import extract, sailparse
from generator.encodings.table import TABLE_PATH

HAVE_MODEL = (extract.MODEL_DIR / "ppc_insts_int.sail").exists()


@unittest.skipUnless(HAVE_MODEL, "powerpc-sail submodule not checked out")
class TestRegeneration(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.fresh = extract.build_table()
        with TABLE_PATH.open() as fh:
            cls.committed = json.load(fh)

    def test_committed_table_matches_the_model(self):
        """The committed table is exactly what the submodule produces now."""
        self.assertEqual(self.fresh["instructions"],
                         self.committed["instructions"])
        self.assertEqual(self.fresh["asm_helpers"],
                         self.committed["asm_helpers"])
        self.assertEqual(self.fresh["sprs"], self.committed["sprs"])

    def test_extraction_is_deterministic(self):
        again = extract.build_table()
        self.assertEqual(json.dumps(again["instructions"], sort_keys=True),
                         json.dumps(self.fresh["instructions"], sort_keys=True))

    def test_selfcheck_passes_on_a_fresh_extraction(self):
        self.assertEqual(extract.selfcheck(self.fresh), [])
        self.assertEqual(extract.check_unique_decode(self.fresh), [])

    def test_every_clause_is_accounted_for(self):
        self.assertEqual(self.fresh["meta"]["instruction_count"],
                         self.fresh["meta"]["encdec_clauses"])


class TestParserPrimitives(unittest.TestCase):
    def test_strip_comments_preserves_line_numbers(self):
        src = "a\n/* one\n   two */\nb\n"
        out = sailparse.strip_comments(src)
        self.assertEqual(out.split("\n")[3], "b")

    def test_bitpattern_widths_and_placement(self):
        terms = sailparse.parse_bitpattern(
            "0b011111 @ rD : ridx @ rA : ridx @ rB : ridx @ oe : bits(1) "
            "@ 0b100001010 @ rc : bits(1)", "test")
        self.assertEqual(terms[0].sail_hi, 31)
        self.assertEqual(terms[0].sail_lo, 26)
        self.assertEqual(terms[1].name, "rD")
        self.assertEqual((terms[1].sail_hi, terms[1].sail_lo), (25, 21))
        self.assertEqual(terms[-1].name, "rc")
        self.assertEqual((terms[-1].sail_hi, terms[-1].sail_lo), (0, 0))

    def test_bitpattern_rejects_wrong_width(self):
        with self.assertRaises(sailparse.SailParseError):
            sailparse.parse_bitpattern("0b011111 @ rD : ridx", "test")

    def test_bitpattern_rejects_unknown_type(self):
        with self.assertRaises(sailparse.SailParseError):
            sailparse.parse_bitpattern(
                "0b011111 @ rD : mystery @ rest : bits(21)", "test")

    def test_ctor_parsing(self):
        self.assertEqual(sailparse.parse_ctor("ADD(rD, rA, rB, oe, rc)", "t"),
                         ("ADD", ["rD", "rA", "rB", "oe", "rc"]))
        self.assertEqual(sailparse.parse_ctor("RFI()", "t"), ("RFI", []))
        self.assertEqual(sailparse.parse_ctor("LFS(f, a, d, true)", "t"),
                         ("LFS", ["f", "a", "d", "true"]))

    def test_asm_expr_parsing_keeps_parens_in_literals(self):
        terms = sailparse.parse_asm_expr(
            '"lwz" ^ spc() ^ reg_name(rD) ^ sep_c() ^ hex_bits_16(d) '
            '^ "(" ^ reg_name(rA) ^ ")"', "t")
        self.assertIsInstance(terms[0], sailparse.AsmLit)
        self.assertEqual(terms[0].text, "lwz")
        self.assertEqual(terms[-1].text, ")")
        self.assertEqual(terms[2].fn, "reg_name")
        self.assertEqual(terms[2].args, ("rD",))

    def test_unknown_field_name_is_an_error_not_a_guess(self):
        from generator.encodings import fieldkinds
        with self.assertRaises(KeyError):
            fieldkinds.kind_of("no_such_field", "test")


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
