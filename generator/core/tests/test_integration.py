"""Integration tests against the real single-step harness.

These are the tests that matter most: everything in test_core.py checks the
plumbing, while these check that the derived read-sets and write-sets are
actually *true of the model*. They are skipped when the harness has not been
built, because requiring a Sail toolchain to run the unit suite would make the
unit suite something nobody runs.

Build the harness first:
    export PATH=/opt/sail/bin:$PATH
    make -C powerpc-sail harness

Run:
    python3 -m unittest generator.core.tests.test_integration -v
"""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from generator.core.harness import DEFAULT_HARNESS, Harness  # noqa: E402
from generator.core.readset import analyze, derive_write_set, self_fuzz  # noqa: E402
from generator.core.state import State, fill_window  # noqa: E402

W = 0x00100000
MSR_CORE = 0x00003000  # real mode, FP available, ME set


def make_state(seed=5, **regs) -> State:
    s = State()
    fill_window(s, seed)
    s.set("cia", W)
    s.set("msr", regs.pop("msr", MSR_CORE))
    for k, v in regs.items():
        s.set(k, v)
    return s


@unittest.skipUnless(DEFAULT_HARNESS.exists(), "single-step harness not built")
class TestFootprintAgainstModel(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.h = Harness()

    @classmethod
    def tearDownClass(cls):
        cls.h.close()

    def test_add_dot_reads_xer_so(self):
        """`add.` copies XER[SO] into CR0's SO bit, so SO is a genuine input.

        This is the dependency that a three-trial random probe missed during
        development -- the reason narrow fields are now swept exhaustively.
        """
        s = make_state(gpr3=5, gpr4=7)
        a = analyze(self.h, s, 0x7CA32215, seed=3)  # add. r5,r3,r4
        self.assertTrue(a.ok, a.selffuzz.first_divergence)
        self.assertEqual(a.reads, {"gpr3", "gpr4", "xer.so"})
        self.assertEqual(a.writes, {"gpr5", "cr0", "nia"})
        self.assertEqual(a.baseline.final.regs["gpr5"], 12)
        self.assertEqual(a.baseline.final.regs["cr0"], 0x4)  # GT

    def test_add_without_rc_does_not_read_xer_so(self):
        """The read-set is per-encoding, not per-mnemonic.

        Rc=0 writes no CR field, so XER[SO] is not consulted. A vector that
        listed it anyway would still be correct, just weaker -- but getting
        this right is the whole argument for sparse inputs.
        """
        s = make_state(gpr3=5, gpr4=7)
        a = analyze(self.h, s, 0x7CA32214, seed=3)  # add r5,r3,r4 (Rc=0)
        self.assertTrue(a.ok, a.selffuzz.first_divergence)
        self.assertEqual(a.reads, {"gpr3", "gpr4"})
        self.assertNotIn("cr0", a.writes)

    def test_addi_of_zero_reads_nothing(self):
        """`addi r3,0,5` -- rA=0 means literal zero, not GPR0."""
        a = analyze(self.h, make_state(), 0x38600005, seed=3)
        self.assertTrue(a.ok, a.selffuzz.first_divergence)
        self.assertEqual(a.reads, set())
        self.assertEqual(a.baseline.final.regs["gpr3"], 5)

    def test_load_reads_base_register_and_reports_exact_memory(self):
        s = make_state(gpr3=W + 0x100)
        a = analyze(self.h, s, 0x80C30000, seed=3)  # lwz r6,0(r3)
        self.assertTrue(a.ok, a.selffuzz.first_divergence)
        self.assertEqual(a.reads, {"gpr3"})
        self.assertEqual(a.writes, {"gpr6", "nia"})
        reads = [x for x in a.baseline.data_accesses() if x.kind == "read"]
        self.assertEqual([(x.addr, x.width) for x in reads], [(W + 0x100, 4)])

    def test_load_widths_are_exact(self):
        for opcode, width, asm in (
            (0x88C30000, 1, "lbz"), (0xA0C30000, 2, "lhz"), (0x80C30000, 4, "lwz")
        ):
            with self.subTest(asm=asm):
                s = make_state(gpr3=W + 0x100)
                a = analyze(self.h, s, opcode, seed=3)
                reads = [x for x in a.baseline.data_accesses() if x.kind == "read"]
                self.assertEqual(reads[0].width, width)

    def test_update_form_writes_its_base_register(self):
        s = make_state(gpr3=W + 0x100)
        a = analyze(self.h, s, 0x84C30004, seed=3)  # lwzu r6,4(r3)
        self.assertTrue(a.ok, a.selffuzz.first_divergence)
        self.assertEqual(a.writes, {"gpr3", "gpr6", "nia"})
        self.assertEqual(a.baseline.final.regs["gpr3"], W + 0x104)

    def test_store_reports_a_memory_write(self):
        s = make_state(gpr3=W + 0x200, gpr5=0xCAFEBABE)
        a = analyze(self.h, s, 0x90A30000, seed=3)  # stw r5,0(r3)
        self.assertTrue(a.ok, a.selffuzz.first_divergence)
        self.assertEqual(a.reads, {"gpr3", "gpr5"})
        writes = a.baseline.mem_writes()
        self.assertEqual([(x.addr, x.width) for x in writes], [(W + 0x200, 4)])
        self.assertEqual(a.baseline.final.read_bytes(W + 0x200, 4),
                         b"\xca\xfe\xba\xbe")

    def test_lwarx_sets_the_reservation(self):
        s = make_state(gpr3=W + 0x100)
        a = analyze(self.h, s, 0x7CC01828, seed=3)  # lwarx r6,0,r3
        self.assertTrue(a.ok, a.selffuzz.first_divergence)
        self.assertIn("reservation", a.writes)
        self.assertEqual(a.baseline.final.regs["reservation"], 1)

    def test_branch_reads_ctr(self):
        s = make_state(ctr=3)
        a = analyze(self.h, s, 0x42000008, seed=3)  # bdnz +8
        self.assertTrue(a.ok, a.selffuzz.first_divergence)
        self.assertIn("ctr", a.reads)
        self.assertIn("ctr", a.writes)
        self.assertEqual(a.baseline.final.regs["ctr"], 2)

    def test_system_call_is_an_exception_outcome(self):
        s = make_state(gpr0=1)  # never the 0x46000D1E halt magic
        a = analyze(self.h, s, 0x44000002, seed=3)  # sc
        self.assertTrue(a.ok, a.selffuzz.first_divergence)
        self.assertEqual(a.baseline.exception, 0x00000C00)
        self.assertIn("srr0", a.writes)
        self.assertIn("srr1", a.writes)

    def test_trap_taken_is_an_exception_outcome(self):
        s = make_state(gpr3=1, gpr4=1)
        a = analyze(self.h, s, 0x7FE32008, seed=3)  # tw 31,r3,r4 -- always traps
        self.assertTrue(a.ok, a.selffuzz.first_divergence)
        self.assertEqual(a.baseline.exception, 0x00000700)

    def test_fp_unavailable_when_msr_fp_clear(self):
        """MSR[FP]=0 makes any FP instruction trap -- MSR really is an input."""
        s = make_state(msr=0x00001000, fpr2=0x3FF0000000000000)
        a = analyze(self.h, s, 0xEC22182A, seed=3)  # fadds f1,f2,f3
        self.assertEqual(a.baseline.exception, 0x00000800)


@unittest.skipUnless(DEFAULT_HARNESS.exists(), "single-step harness not built")
class TestHarnessContract(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.h = Harness()

    @classmethod
    def tearDownClass(cls):
        cls.h.close()

    def test_determinism(self):
        s = make_state(gpr3=5, gpr4=7)
        first = self.h.step(s, 0x7CA32215)
        for _ in range(5):
            again = self.h.step(s, 0x7CA32215)
            self.assertEqual(again.final.regs, first.final.regs)
            self.assertEqual(again.writes, first.writes)

    def test_state_does_not_leak_between_steps(self):
        """Every step resets, so a prior step cannot influence the next one."""
        dirty = make_state(gpr3=0xFFFFFFFF, gpr4=0xFFFFFFFF)
        self.h.step(dirty, 0x7CA32215)
        clean = make_state(gpr3=5, gpr4=7)
        self.assertEqual(self.h.step(clean, 0x7CA32215).final.regs["gpr5"], 12)

    def test_fetch_is_reported_and_excluded_from_data_accesses(self):
        a = self.h.step(make_state(), 0x38600005)
        self.assertTrue(any(x.kind == "fetch" for x in a.accesses))
        self.assertEqual(a.data_accesses(), [])

    def test_write_set_reports_a_write_of_the_value_already_present(self):
        """`add.` writing CR0 the value it already held is still a write.

        Asserts the *guarantee*, not the mechanism. A diff-based harness cannot
        see this write at all and the generator has to recover it by perturbing
        the prior value; a harness that reports writes exactly sees it directly.
        Either way the vector must list CR0, or it tells a runner to expect
        CR0 unchanged and fails correct emulators whenever randomization
        happens to pick a different value.
        """
        s = make_state(gpr3=5, gpr4=7)
        s.set("cr0", 0x4)  # exactly what add. will write
        baseline = self.h.step(s, 0x7CA32215)
        writes = derive_write_set(self.h, s, 0x7CA32215, baseline, seed=1)
        self.assertIn("cr0", writes)

    def test_self_fuzz_rejects_a_deliberately_incomplete_read_set(self):
        s = make_state(gpr3=5, gpr4=7)
        baseline = self.h.step(s, 0x7CA32215)
        writes = derive_write_set(self.h, s, 0x7CA32215, baseline, seed=1)
        sf = self_fuzz(self.h, s, 0x7CA32215, baseline,
                       reads={"gpr3"},  # gpr4 omitted on purpose
                       watch=writes, seed=1, trials=8)
        self.assertFalse(sf.ok)
        self.assertIsNotNone(sf.first_divergence)


@unittest.skipUnless(DEFAULT_HARNESS.exists(), "single-step harness not built")
class TestWindowConfinement(unittest.TestCase):
    """The generator refuses candidates whose EA escapes the window even
    when the step performed no access at all.

    The shipped smoke tier proved the hole: all six stwcx. vectors carried
    out-of-window EAs (one inside the reserved exception-vector page),
    because stwcx. with a clear reservation stores nothing and the window
    check only inspected performed accesses. An external 601 core caught
    one at 0xFFFFFFFE. FORMAT.md 7.2: "every data effective address" lies
    inside the window."""

    def _generate(self, mnemonic, count=6, seed=7):
        from generator.generate import derived_ea, generate
        from generator.core.harness import Harness
        with Harness() as h:
            vectors, stats = generate(mnemonic, count, seed, h,
                                      "smoke", False, core="p601")
        return vectors, stats

    def test_stwcx_eas_are_confined(self):
        from generator.core.state import WINDOW_BASE, WINDOW_SIZE
        vectors, stats = self._generate("stwcx.")
        self.assertTrue(vectors)
        for v in vectors:
            ops = v["asm"].split()[1].split(",")
            ra, rb = int(ops[1][1:]), int(ops[2][1:])
            g = {int(k): int(x, 16)
                 for k, x in v["initial"].get("gpr", {}).items()}
            ea = ((g.get(ra, 0) if ra else 0) + g.get(rb, 0)) & 0xFFFFFFFF
            self.assertTrue(
                WINDOW_BASE <= ea and ea + 4 <= WINDOW_BASE + WINDOW_SIZE,
                f"{v['name']}: EA 0x{ea:08X} escaped the window")

    def test_dar_outputs_are_confined(self):
        from generator.core.state import WINDOW_BASE, WINDOW_SIZE
        # lmw with a large negative displacement used to fault with a DAR
        # near the 4 GB wrap; the dar check now rejects such candidates.
        vectors, stats = self._generate("lmw")
        for v in vectors:
            dar = v["final"].get("dar")
            if dar is not None:
                d = int(dar, 16)
                self.assertTrue(
                    WINDOW_BASE <= d < WINDOW_BASE + WINDOW_SIZE,
                    f"{v['name']}: DAR {dar} escaped the window")


if __name__ == "__main__":
    unittest.main()
