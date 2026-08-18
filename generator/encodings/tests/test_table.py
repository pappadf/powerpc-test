"""Tests for the extracted encoding table itself.

These run against the committed ``tables/encodings.json`` and need neither
Sail nor the built emulator.
"""

import unittest

from generator.encodings import table as T
from generator.encodings.extract import check_unique_decode, selfcheck


def _raw_table():
    import json
    with T.TABLE_PATH.open() as fh:
        return json.load(fh)


class TestLayoutSelfCheck(unittest.TestCase):
    """The round-trip self-check the brief asks for, as a test."""

    @classmethod
    def setUpClass(cls):
        cls.raw = _raw_table()

    def test_layouts_tile_the_word_and_round_trip(self):
        problems = selfcheck(self.raw)
        self.assertEqual(problems, [], "\n".join(problems))

    def test_no_two_encodings_can_claim_the_same_word(self):
        problems = check_unique_decode(self.raw)
        self.assertEqual(problems, [], "\n".join(problems))

    def test_every_instruction_is_parsed_not_hand_transcribed(self):
        origins = {e["origin"] for e in self.raw["instructions"]}
        self.assertEqual(origins, {"parsed"})

    def test_table_covers_every_encdec_clause(self):
        # Every encdec clause in the instruction files becomes exactly one
        # table entry.  (ILLEGAL lives in ppc_insts_end.sail, which is not an
        # instruction file, so it is not in this count at all.)
        self.assertEqual(len(self.raw["instructions"]),
                         self.raw["meta"]["encdec_clauses"])

    def test_no_instruction_lost_its_assembly_clause(self):
        # 186 constructors, each with one assembly clause, plus ILLEGAL's
        self.assertEqual(self.raw["meta"]["assembly_clauses"], 186)


class TestFieldRoundTrip(unittest.TestCase):
    """encode -> decode is the identity on every field of every instruction."""

    @classmethod
    def setUpClass(cls):
        cls.t = T.load()

    def test_exhaustive_single_field_round_trip(self):
        for inst in self.t:
            with self.subTest(inst.mnemonic):
                for f in inst.fields:
                    for value in (0, 1, f.max, f.max // 2, f.max - 1):
                        values = {g.name: 0 for g in inst.fields}
                        values[f.name] = value
                        word = inst.encode(values)
                        self.assertTrue(inst.matches(word))
                        self.assertEqual(inst.decode(word)[f.name], value)
                        self.assertIs(self.t.decode_word(word), inst)

    def test_encode_rejects_out_of_range(self):
        add = self.t["add"]
        with self.assertRaises(ValueError):
            add.encode({"rD": 32, "rA": 0, "rB": 0, "oe": 0, "rc": 0})

    def test_encode_requires_every_field(self):
        add = self.t["add"]
        with self.assertRaises(KeyError):
            add.encode({"rD": 1, "rA": 0, "rB": 0, "oe": 0})

    def test_negative_immediates_are_accepted_as_written(self):
        addi = self.t["addi"]
        self.assertEqual(addi.encode({"rD": 3, "rA": 0, "simm": -1}),
                         addi.encode({"rD": 3, "rA": 0, "simm": 0xFFFF}))

    def test_signed_value_interpretation(self):
        simm = self.t["addi"].field("simm")
        self.assertEqual(simm.signed_value(0xFFFF), -1)
        self.assertEqual(simm.signed_value(0x8000), -32768)
        self.assertEqual(simm.signed_value(0x7FFF), 32767)


class TestKnownGoodEncodings(unittest.TestCase):
    """Encodings taken from the model's own smoke test (model/main.sail).

    These are known correct: the model executes them and asserts the results,
    so they pin the field layout independently of this extractor.
    """

    KNOWN = [
        (0x7CA32215, "add.", "add. r5,r3,r4"),
        (0x80C00100, "lwz", "lwz r6,0x100(r0)"),
        (0x38600005, "addi", "addi r3,r0,0x5"),
        (0x3C004600, "addis", "addis r0,r0,0x4600"),
        (0x60000D1E, "ori", "ori r0,r0,0xd1e"),
        (0x90A00100, "stw", "stw r5,0x100(r0)"),
        (0x44000002, "sc", "sc 0x2"),
        (0x38800007, "addi", "addi r4,r0,0x7"),
        (0x38600000, "addi", "addi r3,r0,0x0"),
    ]

    @classmethod
    def setUpClass(cls):
        cls.t = T.load()

    def test_known_words_decode_and_disassemble(self):
        for word, mnemonic, asm in self.KNOWN:
            with self.subTest(hex(word)):
                inst = self.t.decode_word(word)
                self.assertIsNotNone(inst, f"{word:#010x} did not decode")
                self.assertEqual(inst.disassemble_word(word), asm)
                # the '.' suffix comes from Rc, so the table key drops it
                self.assertEqual(inst.mnemonic, mnemonic.rstrip("."))

    def test_known_words_can_be_rebuilt_from_fields(self):
        for word, _, _ in self.KNOWN:
            with self.subTest(hex(word)):
                inst = self.t.decode_word(word)
                self.assertEqual(inst.encode(inst.decode(word)), word)

    def test_add_dot_built_from_named_operands(self):
        add = self.t["add"]
        self.assertEqual(
            add.encode({"rD": 5, "rA": 3, "rB": 4, "oe": 0, "rc": 1}),
            0x7CA32215,
        )

    def test_lwz_built_from_named_operands(self):
        lwz = self.t["lwz"]
        self.assertEqual(lwz.encode({"rD": 6, "rA": 0, "d": 0x0100}), 0x80C00100)

    def test_sc_is_the_only_defined_encoding(self):
        sc = self.t["sc"]
        self.assertEqual(sc.encode({"lo": 0x0002}), 0x44000002)


class TestSprNumbering(unittest.TestCase):
    """The 601's split SPR field and its dual numbering."""

    @classmethod
    def setUpClass(cls):
        cls.t = T.load()

    def test_field_swizzle_is_an_involution(self):
        for n in range(1024):
            self.assertEqual(T.spr_number(T.spr_field(n)), n)

    def test_mflr_encoding(self):
        # mflr r3 == mfspr r3, LR(8) == 0x7C6802A6
        mfspr = self.t["mfspr"]
        self.assertEqual(mfspr.encode({"rD": 3, "sprf": T.spr_field(8)}),
                         0x7C6802A6)

    def test_mtctr_encoding(self):
        # mtctr r0 == mtspr CTR(9), r0 == 0x7C0903A6
        mtspr = self.t["mtspr"]
        self.assertEqual(mtspr.encode({"rS": 0, "sprf": T.spr_field(9)}),
                         0x7C0903A6)

    def test_dual_numbering_is_present(self):
        # 601 user-level reads of RTCU/RTCL/DEC, and the supervisor-only
        # write encodings of RTCU/RTCL (MPC601UM §2.2.5.3)
        for n in (4, 5, 6):
            self.assertIn(n, self.t.spr_readable)
            self.assertNotIn(n, self.t.spr_writable)
        for n in (20, 21):
            self.assertIn(n, self.t.spr_writable)
            self.assertNotIn(n, self.t.spr_readable)
        self.assertIn(22, self.t.spr_readable)   # supervisor DEC read
        self.assertIn(0, self.t.spr_readable)    # MQ

    def test_pvr_is_read_only(self):
        self.assertIn(287, self.t.spr_readable)
        self.assertNotIn(287, self.t.spr_writable)


class TestDerivedSemantics(unittest.TestCase):
    """Annotations derived from the execute clauses, not the encoding."""

    @classmethod
    def setUpClass(cls):
        cls.t = T.load()

    def test_ra_or_zero_is_marked_on_non_update_forms(self):
        for m in ("lwz", "lwzx", "stw", "stwx", "addi", "addis", "lswi"):
            self.assertEqual(self.t[m].ra_or_zero, ["rA"], m)

    def test_ra_or_zero_is_absent_on_update_forms(self):
        for m in ("lwzu", "lwzux", "stwu", "stwux"):
            self.assertEqual(self.t[m].ra_or_zero, [], m)
            self.assertTrue(self.t[m].update_form, m)

    def test_arithmetic_has_no_ra_or_zero(self):
        for m in ("add", "subf", "and", "or"):
            self.assertEqual(self.t[m].ra_or_zero, [], m)

    def test_update_forms_counted(self):
        self.assertEqual(sum(1 for i in self.t if i.update_form), 30)


class TestFormats(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.t = T.load()

    def test_spot_check_format_classes(self):
        expected = {
            "b": "I", "bc": "B", "sc": "SC", "lwz": "D", "lwzx": "X",
            "bclr": "XL", "mfspr": "XFX", "mtcrf": "XFX", "mtfsf": "XFL",
            "add": "XO", "fadd": "A", "rlwinm": "M", "rlmi": "M",
        }
        for mnemonic, fmt in expected.items():
            self.assertEqual(self.t[mnemonic].format, fmt, mnemonic)

    def test_all_the_manual_s_601_format_classes_appear(self):
        seen = set(self.t.by_format())
        self.assertEqual(
            seen,
            {"I", "B", "SC", "D", "X", "XL", "XFX", "XFL", "XO", "A", "M"},
        )


class TestPowerHoldovers(unittest.TestCase):
    """The 28 POWER instructions the 601 kept (the 601 scope in docs/DECISIONS.md)."""

    HOLDOVERS = [
        "abs", "nabs", "doz", "dozi", "mul", "div", "divs", "rlmi", "rrib",
        "maskg", "maskir", "sle", "sre", "sleq", "sreq", "slq", "srq", "sliq",
        "sriq", "slliq", "srliq", "sllq", "srlq", "sraiq", "sraq", "srea",
        "lscbx", "clcs",
    ]

    def test_all_28_are_modelled(self):
        t = T.load()
        self.assertEqual(len(self.HOLDOVERS), 28)
        for m in self.HOLDOVERS:
            self.assertIn(m, t, m)
            self.assertTrue(t[m].ctor.startswith("P601_"), m)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
