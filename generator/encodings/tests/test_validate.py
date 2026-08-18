"""Cross-validation against the built emulator's own decoder.

Skipped when ``powerpc-sail/build/ppc_p601`` is absent, so the rest of the
suite still runs on a machine without Sail.  Run the full sweep separately::

    python3 -m generator.encodings.validate -n 250
"""

import unittest

from generator.encodings import generate as G
from generator.encodings import validate as V
from generator.encodings.table import load

HAVE_EMULATOR = V.EMULATOR.exists()


@unittest.skipUnless(HAVE_EMULATOR, "powerpc-sail emulator not built")
class TestAgainstEmulator(unittest.TestCase):
    """The claim under test: a generated opcode decodes, in the model, to the
    instruction it was generated for — with the operands it was given."""

    @classmethod
    def setUpClass(cls):
        cls.t = load()

    def _check(self, cands):
        bad = [r for r in V.check(cands) if not r.ok]
        self.assertEqual(bad, [], "\n".join(r.describe() for r in bad))

    def test_known_good_words_disassemble_as_expected(self):
        for word, asm in (
            (0x7CA32215, "add. r5,r3,r4"),
            (0x80C00100, "lwz r6,0x100(r0)"),
            (0x38600005, "addi r3,r0,0x5"),
            (0x3C004600, "addis r0,r0,0x4600"),
            (0x60000D1E, "ori r0,r0,0xd1e"),
            (0x90A00100, "stw r5,0x100(r0)"),
            (0x44000002, "sc 0x2"),
        ):
            with self.subTest(hex(word)):
                self.assertEqual(V.disassemble_one(word), asm)

    def test_sample_of_every_instruction(self):
        self._check(V.sample(self.t.mnemonics(), seed=5, n=4, invalid=False))

    def test_invalid_forms_of_every_instruction(self):
        """Reserved-bit variants must really fail to decode in the model.

        This is the invalid-form divergence in spec/FORMAT.md observed rather than assumed: the model sends
        them to ILLEGAL, which is why they belong in ``model-choice/``.
        """
        self._check(c for m in self.t.mnemonics()
                    for c in G.candidates(m, seed=5, tiers=(G.MODEL_CHOICE,),
                                          table=self.t))

    def test_deep_sample_of_the_trickier_forms(self):
        tricky = ["mfspr", "mtspr", "mtcrf", "mtfsf", "mtfsfi", "mcrf", "mcrxr",
                  "mtsr", "mfsr", "bc", "bclr", "bcctr", "b", "sc", "rlwimi",
                  "rlwinm", "rlwnm", "rlmi", "lswi", "stswi", "cmp", "cmpli",
                  "fmadd", "fnmsubs", "fctiwz", "lfsu", "stfdux", "lscbx",
                  "clcs", "srawi", "tw", "twi"]
        self._check(V.sample(tricky, seed=9, n=64))


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
