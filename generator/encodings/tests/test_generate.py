"""Tests for candidate generation: determinism, coverage, tagging."""

import unittest

from generator.encodings import fieldkinds
from generator.encodings import generate as G
from generator.encodings import table as T


class TestDeterminism(unittest.TestCase):
    def test_same_seed_same_candidates(self):
        for m in ("add", "lwzu", "bc", "mfspr", "fmadds"):
            a = list(G.candidates(m, seed=42, n=50))
            b = list(G.candidates(m, seed=42, n=50))
            self.assertEqual(a, b, m)

    def test_different_seeds_differ(self):
        a = [c.opcode for c in G.candidates("add", seed=1, n=50)]
        b = [c.opcode for c in G.candidates("add", seed=2, n=50)]
        self.assertNotEqual(a, b)

    def test_seed_may_be_any_stringifiable_value(self):
        a = [c.opcode for c in G.candidates("add", seed="0x1234", n=10)]
        b = [c.opcode for c in G.candidates("add", seed="0x1234", n=10)]
        self.assertEqual(a, b)

    def test_prefix_property(self):
        """A shorter request is a prefix of a longer one, same seed."""
        short = list(G.candidates("add", seed=5, n=10))
        long = list(G.candidates("add", seed=5, n=40))
        self.assertEqual(short, long[:10])

    def test_candidates_are_distinct(self):
        for m in ("add", "rlwinm", "lwz"):
            words = [c.opcode for c in G.candidates(m, seed=3, n=200)]
            self.assertEqual(len(words), len(set(words)), m)


class TestCandidateValidity(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.t = T.load()

    def test_every_normative_candidate_decodes_to_its_instruction(self):
        for m in self.t.mnemonics():
            with self.subTest(m):
                inst = self.t[m]
                for c in G.candidates(m, seed=11, n=12, table=self.t):
                    self.assertTrue(inst.matches(c.opcode))
                    self.assertIs(self.t.decode_word(c.opcode), inst)
                    self.assertEqual(inst.decode(c.opcode), c.fields)
                    self.assertEqual(inst.disassemble(c.fields), c.asm)

    def test_no_normative_candidate_is_an_invalid_form(self):
        for m in self.t.mnemonics():
            with self.subTest(m):
                for c in G.candidates(m, seed=13, n=25, table=self.t):
                    self.assertIn(G.NORMATIVE, c.tags)
                    self.assertNotIn(G.MODEL_CHOICE, c.tags)
                    self.assertFalse(
                        any(t.startswith("invalid:") for t in c.tags),
                        f"{m} {c.hexword} {sorted(c.tags)}",
                    )
                    self.assertNotIn("decodes:illegal", c.tags)

    def test_bo_is_always_architecturally_valid_when_normative(self):
        for m in ("bc", "bclr", "bcctr"):
            inst = self.t[m]
            for c in G.candidates(m, seed=17, n=200, table=self.t):
                self.assertIn(c.fields["bo"], fieldkinds.VALID_BO, m)

    def test_compare_l_bit_is_never_set_when_normative(self):
        for m in ("cmp", "cmpl", "cmpi", "cmpli"):
            for c in G.candidates(m, seed=19, n=200, table=self.t):
                self.assertEqual(c.fields["l"], 0, m)

    def test_spr_fields_name_implemented_registers(self):
        for m, domain in (("mfspr", self.t.spr_readable),
                          ("mtspr", self.t.spr_writable)):
            for c in G.candidates(m, seed=23, n=200, table=self.t):
                self.assertIn(T.spr_number(c.fields["sprf"]), domain, m)

    def test_mcrf_lk_is_never_set_when_normative(self):
        for c in G.candidates("mcrf", seed=29, n=200, table=self.t):
            self.assertEqual(c.fields["lk"], 0)


class TestCoverageOfFieldRanges(unittest.TestCase):
    """The corner sweep must actually reach every field's corners."""

    @classmethod
    def setUpClass(cls):
        cls.t = T.load()

    def test_r0_corner_is_reached_for_every_register_field(self):
        for m in self.t.mnemonics():
            inst = self.t[m]
            gprs = [f for f in inst.fields if f.kind in ("gpr", "fpr")]
            if not gprs:
                continue
            seen = {f.name: set() for f in gprs}
            for c in G.candidates(m, seed=31, table=self.t):
                for f in gprs:
                    seen[f.name].add(c.fields[f.name])
            for f in gprs:
                with self.subTest(f"{m}.{f.name}"):
                    self.assertIn(0, seen[f.name])
                    self.assertIn(31, seen[f.name])

    def test_flag_cross_product_is_complete(self):
        for m in ("add", "bc", "b", "rlwinm"):
            inst = self.t[m]
            flags = [f.name for f in inst.flag_fields]
            if not flags:
                continue
            combos = {
                tuple(c.fields[n] for n in flags)
                for c in G.candidates(m, seed=37, table=self.t)
            }
            self.assertEqual(len(combos), 1 << len(flags), m)

    def test_sign_boundaries_of_immediates_are_reached(self):
        for m, fname in (("addi", "simm"), ("lwz", "d"), ("ori", "uimm")):
            values = {c.fields[fname]
                      for c in G.candidates(m, seed=41, table=self.t)}
            for probe in (0x0000, 0x0001, 0x7FFF, 0x8000, 0xFFFF):
                self.assertIn(probe, values, f"{m}.{fname} missing {probe:#06x}")

    def test_every_valid_bo_encoding_is_generated(self):
        values = {c.fields["bo"] for c in G.candidates("bc", seed=43)}
        self.assertEqual(values, set(fieldkinds.VALID_BO))

    def test_every_implemented_spr_is_named(self):
        t = self.t
        got = {T.spr_number(c.fields["sprf"])
               for c in G.candidates("mfspr", seed=47, table=t)}
        self.assertTrue(set(t.spr_readable) <= got)
        got = {T.spr_number(c.fields["sprf"])
               for c in G.candidates("mtspr", seed=47, table=t)}
        self.assertTrue(set(t.spr_writable) <= got)


class TestInvalidForms(unittest.TestCase):
    """Invalid-form variants: tagged, separated, never normative."""

    @classmethod
    def setUpClass(cls):
        cls.t = T.load()

    def test_invalid_candidates_are_all_tagged_model_choice(self):
        total = 0
        for m in self.t.mnemonics():
            for c in G.candidates(m, seed=53, tiers=(G.MODEL_CHOICE,),
                                  table=self.t):
                total += 1
                self.assertIn(G.MODEL_CHOICE, c.tags, m)
                self.assertNotIn(G.NORMATIVE, c.tags, m)
                self.assertTrue(any(t.startswith("invalid:") for t in c.tags),
                                f"{m} {c.hexword}")
        self.assertGreater(total, 200)

    def test_reserved_bit_variants_do_not_decode(self):
        for m in self.t.mnemonics():
            inst = self.t[m]
            for c in G.candidates(m, seed=59, tiers=(G.MODEL_CHOICE,),
                                  table=self.t):
                if "invalid:reserved" in c.tags:
                    with self.subTest(f"{m} {c.hexword}"):
                        self.assertFalse(inst.matches(c.opcode))
                        self.assertIn("decodes:illegal", c.tags)
                        self.assertTrue(c.asm.startswith(".long "))

    def test_instructions_with_reserved_bits_get_reserved_variants(self):
        withres = [i for i in self.t if i.reserved]
        self.assertGreater(len(withres), 50)
        for inst in withres[:20]:
            tags = set()
            for c in G.candidates(inst.mnemonic, seed=61,
                                  tiers=(G.MODEL_CHOICE,), table=self.t):
                tags |= c.tags
            self.assertIn("invalid:reserved", tags, inst.mnemonic)

    def test_invalid_bo_variants(self):
        got = {c.fields["bo"]
               for c in G.candidates("bc", seed=67, tiers=(G.MODEL_CHOICE,))
               if "invalid:bo" in c.tags}
        self.assertEqual(got, set(fieldkinds.INVALID_BO))

    def test_invalid_l_bit_variant(self):
        got = [c for c in G.candidates("cmp", seed=71, tiers=(G.MODEL_CHOICE,))
               if "invalid:l-bit" in c.tags]
        self.assertTrue(got)
        self.assertTrue(all(c.fields["l"] == 1 for c in got))

    def test_invalid_spr_numbers_are_unimplemented(self):
        t = self.t
        got = [c for c in G.candidates("mfspr", seed=73,
                                       tiers=(G.MODEL_CHOICE,), table=t)
               if "invalid:spr" in c.tags]
        self.assertTrue(got)
        for c in got:
            self.assertNotIn(T.spr_number(c.fields["sprf"]), t.spr_readable)

    def test_update_form_invalids(self):
        tags = set()
        for c in G.candidates("lwzu", seed=79, tiers=(G.MODEL_CHOICE,)):
            tags |= c.tags
        self.assertIn("invalid:update-ra0", tags)
        self.assertIn("invalid:update-ra-eq-rd", tags)

    def test_sc_low_halfword_variants(self):
        got = [c for c in G.candidates("sc", seed=83, tiers=(G.MODEL_CHOICE,))
               if "invalid:sc-lo" in c.tags]
        self.assertTrue(got)
        for c in got:
            self.assertNotEqual(c.fields["lo"], fieldkinds.SC_LO_VALID)


class TestSemanticTags(unittest.TestCase):
    def test_ra0_tag_tracks_the_rA_or_zero_corner(self):
        t = T.load()
        for c in G.candidates("lwz", seed=89, n=200, table=t):
            self.assertEqual("ra0" in c.tags, c.fields["rA"] == 0)

    def test_timing_tag_on_rtc_and_dec_accesses(self):
        t = T.load()
        for c in G.candidates("mfspr", seed=97, n=400, table=t):
            n = T.spr_number(c.fields["sprf"])
            self.assertEqual("timing" in c.tags, n in (4, 5, 6, 20, 21, 22))

    def test_asm_matches_the_table_renderer(self):
        t = T.load()
        for m in ("add", "lwz", "bc", "mtfsf", "fmadd"):
            for c in G.candidates(m, seed=101, n=30, table=t):
                self.assertEqual(c.asm, t[m].disassemble(c.fields))


class TestBoTable(unittest.TestCase):
    """The manual's BO encoding table (MPC601UM ch. 10, bcx)."""

    def test_seventeen_valid_encodings(self):
        self.assertEqual(len(fieldkinds.VALID_BO), 17)
        self.assertEqual(len(fieldkinds.INVALID_BO), 15)
        self.assertEqual(fieldkinds.VALID_BO | fieldkinds.INVALID_BO,
                         set(range(32)))

    def test_known_bo_values(self):
        # 0b01100 (12) = branch if condition true, no CTR decrement -- the
        # BO of a plain 'bt'; 0b10100 (20) = branch always.
        for v in (0, 1, 2, 3, 4, 5, 8, 9, 10, 11, 12, 13, 16, 17, 18, 19, 20):
            self.assertIn(v, fieldkinds.VALID_BO, v)
        for v in (6, 7, 14, 15, 21, 22, 31):
            self.assertIn(v, fieldkinds.INVALID_BO, v)


class TestApiSurface(unittest.TestCase):
    def test_public_api(self):
        from generator import encodings
        names = encodings.instructions()
        self.assertEqual(len(names), 206)
        self.assertIn("add", names)
        flds = encodings.fields("add")
        self.assertEqual([f.name for f in flds], ["rD", "rA", "rB", "oe", "rc"])
        cands = list(encodings.candidates("add", seed=0, n=5))
        self.assertEqual(len(cands), 5)
        opcode, asm, tags, mnemonic, fields = cands[0]
        self.assertIsInstance(opcode, int)
        self.assertIsInstance(asm, str)
        self.assertIn(encodings.NORMATIVE, tags)
        self.assertEqual(mnemonic, "add")
        self.assertEqual(set(fields), {"rD", "rA", "rB", "oe", "rc"})

    def test_unknown_mnemonic_raises(self):
        from generator import encodings
        with self.assertRaises(KeyError):
            list(encodings.candidates("nosuchinsn"))


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
