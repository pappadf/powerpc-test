"""Unit tests for generator/core.

Covers the parts that need no built harness. The probing and self-fuzz logic in
readset.py is exercised end-to-end by the generation pipeline's integration
tests, since it is meaningless without a real model to step.

Run:  python3 -m unittest discover -s generator/core/tests -t .
"""

import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from core import emit, state, vector  # noqa: E402
from core.harness import Access, StepResult, _coalesce  # noqa: E402


class TestStateVocabulary(unittest.TestCase):
    def test_element_inventory_is_complete(self):
        # Every group of the the architected-state inventory in spec/FORMAT.md architected-state inventory.
        for n in range(32):
            self.assertIn(f"gpr{n}", state.ELEMENTS)
            self.assertIn(f"fpr{n}", state.ELEMENTS)
        for n in range(8):
            self.assertIn(f"cr{n}", state.ELEMENTS)
        for n in range(16):
            self.assertIn(f"sr{n}", state.ELEMENTS)
        for n in range(4):
            self.assertIn(f"sprg{n}", state.ELEMENTS)
            self.assertIn(f"batu{n}", state.ELEMENTS)
            self.assertIn(f"batl{n}", state.ELEMENTS)
        for name in ("cia", "nia", "lr", "ctr", "msr", "srr0", "srr1", "dar",
                     "dsisr", "dec", "rtcu", "rtcl", "sdr1", "ear", "mq",
                     "hid0", "hid1", "iabr", "dabr", "pir", "reservation"):
            self.assertIn(name, state.ELEMENTS)

    def test_widths(self):
        self.assertEqual(state.width_of("gpr0"), 32)
        self.assertEqual(state.width_of("fpr0"), 64)
        self.assertEqual(state.width_of("cr3"), 4)
        self.assertEqual(state.width_of("xer.ca"), 1)
        self.assertEqual(state.width_of("xer.cmpb"), 8)
        self.assertEqual(state.width_of("xer.bc"), 7)
        self.assertEqual(state.width_of("fpscr.rn"), 2)
        self.assertEqual(state.width_of("fpscr.fprf"), 5)
        self.assertEqual(state.width_of("reservation"), 1)
        self.assertEqual(state.width_of("mem:0x00100000+4"), 32)

    def test_fpcc_is_not_an_element(self):
        # fpcc is fprf[3:0]; listing both would let a vector pin the same bits
        # twice with contradictory values (docs/DECISIONS.md §3.3).
        self.assertNotIn("fpscr.fpcc", state.ELEMENTS)

    def test_reservation_has_no_address(self):
        # The 601's stwcx. succeeds on the flag alone, so a single-processor
        # vector cannot observe a reserved address (DECISIONS.md §1).
        self.assertNotIn("reservation.addr", state.ELEMENTS)

    def test_format_value_pads_to_width(self):
        self.assertEqual(state.format_value("gpr3", 12), "0x0000000C")
        self.assertEqual(state.format_value("fpr0", 1), "0x0000000000000001")
        self.assertEqual(state.format_value("cr0", 4), "0x4")
        self.assertEqual(state.format_value("xer.ca", 1), "0x1")
        self.assertEqual(state.format_value("fpscr.fprf", 0x11), "0x11")

    def test_format_value_masks_overflow(self):
        self.assertEqual(state.format_value("cr0", 0xFF), "0xF")
        self.assertEqual(state.format_value("xer.bc", 0xFF), "0x7F")

    def test_parse_value_tolerates_underscores(self):
        self.assertEqual(state.parse_value("0x0000_000C"), 12)
        self.assertEqual(state.parse_value("0xdeadbeef"), 0xDEADBEEF)

    def test_randomization_envelope(self):
        # Freely randomizable (the randomization envelope in spec/RUNNING.md).
        for name in ("gpr5", "fpr9", "cr3", "lr", "ctr", "mq", "sprg2",
                     "srr0", "srr1", "dar", "dsisr", "xer.ca", "fpscr.rn"):
            self.assertTrue(state.is_randomizable(name), name)
        # Excluded: MSR is always fully specified; MMU and debug registers have
        # side effects; RTC/DEC move on their own on hardware.
        for name in ("msr", "sdr1", "ear", "hid0", "hid1", "iabr", "dabr",
                     "pir", "dec", "rtcu", "rtcl", "sr0", "sr15",
                     "batu0", "batl3", "cia", "nia", "reservation"):
            self.assertFalse(state.is_randomizable(name), name)

    def test_srr_not_confused_with_segment_registers(self):
        # "srr0".startswith("sr") -- the envelope check must not mistake the
        # save/restore registers for segment registers.
        self.assertTrue(state.is_randomizable("srr0"))
        self.assertFalse(state.is_randomizable("sr0"))

    def test_unknown_element_rejected(self):
        with self.assertRaises(KeyError):
            state.width_of("gpr32")
        with self.assertRaises(KeyError):
            state.State().set("nosuchreg", 1)

    def test_fpscr_vocabulary_is_per_core(self):
        """VXSOFT/VXSQRT/NI exist on every core but the 601 (MPCFPE32B
        Table 2-4 against MPC601UM Table 2-1), spliced in the harness's
        registration order -- bit order."""
        e601 = state.elements_for("p601")
        for name in ("fpscr.vxsoft", "fpscr.vxsqrt", "fpscr.ni"):
            self.assertNotIn(name, e601)
        for core in ("p603", "p604", "p604e", "p750"):
            e = state.elements_for(core)
            names = list(e)
            for name in ("fpscr.vxsoft", "fpscr.vxsqrt", "fpscr.ni"):
                self.assertIn(name, e, core)
                self.assertEqual(e[name], 1)
            # bit order: fprf > vxsoft(10) > vxsqrt(9) > vxcvi(8), xe > ni(2) > rn
            self.assertLess(names.index("fpscr.fprf"),
                            names.index("fpscr.vxsoft"))
            self.assertLess(names.index("fpscr.vxsoft"),
                            names.index("fpscr.vxsqrt"))
            self.assertLess(names.index("fpscr.vxsqrt"),
                            names.index("fpscr.vxcvi"))
            self.assertLess(names.index("fpscr.xe"), names.index("fpscr.ni"))
            self.assertLess(names.index("fpscr.ni"), names.index("fpscr.rn"))

    def test_vxsoft_vxsqrt_summarize_into_vx_on_later_cores(self):
        """On the cores that implement them they are ordinary invalid-
        operation bits: VX is their OR too. On the 601 they are not
        elements and cannot contribute."""
        saved = state.ACTIVE_CORE
        try:
            state.select_core("p604")
            regs = {"fpscr.vxsoft": 1}
            state.derive_fpscr_summary(regs)
            self.assertEqual(regs["fpscr.vx"], 1)
            state.select_core("p601")
            regs = {"fpscr.vxsoft": 1}   # stale key: not an element here
            state.derive_fpscr_summary(regs)
            self.assertEqual(regs["fpscr.vx"], 0)
        finally:
            state.select_core(saved)

    def test_ni_is_not_randomizable(self):
        """The model carries NI as state without the non-IEEE mode's
        semantics, so a runner must not randomize it."""
        saved = state.ACTIVE_CORE
        try:
            state.select_core("p750")
            self.assertFalse(state.is_randomizable("fpscr.ni"))
            self.assertTrue(state.is_randomizable("fpscr.vxsqrt"))
        finally:
            state.select_core(saved)

    def test_state_diff(self):
        a, b = state.State(), state.State()
        a.set("gpr3", 5)
        b.set("gpr3", 6)
        b.set("lr", 1)
        b.write_bytes(0x00100000, b"\xAA")
        self.assertEqual(a.diff(b), ["gpr3", "lr", "mem:0x00100000+1"])


class TestCoalesce(unittest.TestCase):
    def test_contiguous_runs_merge(self):
        mem = {0x100: 0xDE, 0x101: 0xAD, 0x200: 0xBE}
        self.assertEqual(_coalesce(mem), [(0x100, b"\xde\xad"), (0x200, b"\xbe")])

    def test_empty(self):
        self.assertEqual(_coalesce({}), [])


class TestVectorBuild(unittest.TestCase):
    def _add_step(self):
        """A stand-in for `add. r5,r3,r4` with r3=5, r4=7."""
        initial = state.State()
        initial.set("gpr3", 5)
        initial.set("gpr4", 7)
        initial.set("cia", 0x00100000)
        initial.set("msr", 0x00001000)
        initial.set("gpr5", 0xDEADBEEF)  # unlisted; must not reach the vector
        final = state.State()
        final.regs.update({"gpr5": 12, "cr0": 0x4, "nia": 0x00100004,
                           "msr": 0x00001000})
        result = StepResult(
            final=final,
            writes={"gpr5", "cr0", "nia"},
            accesses=[Access("fetch", 0x00100000, 4)],
        )
        return initial, result

    def test_sparse_inputs_only_list_the_read_set(self):
        initial, result = self._add_step()
        v = vector.build_vector("add. 0001", 0x7CA32215, "add. r5,r3,r4",
                                initial, result, reads={"gpr3", "gpr4", "xer.so"})
        self.assertEqual(set(v["initial"]["gpr"]), {"3", "4"})
        self.assertNotIn("5", v["initial"]["gpr"])  # written, not read
        self.assertIn("xer", v["initial"])
        # cia and msr are always present (the per-vector shape in spec/FORMAT.md).
        self.assertIn("cia", v["initial"])
        self.assertIn("msr", v["initial"])

    def test_outputs_list_only_writes(self):
        initial, result = self._add_step()
        v = vector.build_vector("add. 0001", 0x7CA32215, "add. r5,r3,r4",
                                initial, result, reads={"gpr3", "gpr4"})
        self.assertEqual(v["final"]["gpr"], {"5": "0x0000000C"})
        self.assertEqual(v["final"]["cr"], {"0": "0x4"})
        self.assertEqual(v["final"]["nia"], "0x00100004")

    def test_undefined_outputs_are_moved_out_of_final(self):
        # An output the architecture leaves undefined must not be asserted:
        # a correct emulator may clobber it (the three output categories in spec/RUNNING.md category 3).
        initial, result = self._add_step()
        result.writes.add("mq")
        result.final.regs["mq"] = 0x1234
        v = vector.build_vector("x", 0x7CA32215, "add.", initial, result,
                                reads={"gpr3"}, undefined=["mq"])
        self.assertNotIn("mq", v["final"])
        self.assertEqual(v["undefined"], ["mq"])
        self.assertIn("mq", v["writes"])  # still reported as written

    def test_name_survives_undefined_memory_entries(self):
        """The vector's name must not be clobbered by the undefined list.

        A loop variable named `name` once shadowed the parameter, so every
        vector with an undefined element was emitted named after that element
        -- `div` vectors all came out called "mq". The spec validator caught it
        as a duplicate-name error, which is the wrong place to find a variable
        shadowing bug.
        """
        initial, result = self._add_step()
        result.writes.add("mq")
        result.final.regs["mq"] = 0x1234
        result.accesses.append(Access("write", 0x00100200, 4))
        v = vector.build_vector("add. 0007", 0x7CA32215, "add.", initial, result,
                                reads={"gpr3"},
                                undefined=["mq", "mem:0x00100200+4"])
        self.assertEqual(v["name"], "add. 0007")
        # ...and the undefined range must not also be stated in final.mem.
        self.assertEqual(v["final"].get("mem", []), [])

    def test_fetch_excluded_from_accesses(self):
        # Decision D1: the fetch is real but is not part of a core footprint.
        initial, result = self._add_step()
        v = vector.build_vector("x", 0x7CA32215, "add.", initial, result, reads=set())
        self.assertEqual(v["accesses"], [])

    def test_memory_read_becomes_initial_mem(self):
        initial, result = self._add_step()
        initial.write_bytes(0x00100100, b"\x00\x00\x00\x0C")
        result.accesses.append(Access("read", 0x00100100, 4))
        v = vector.build_vector("x", 0x80C00100, "lwz", initial, result, reads=set())
        self.assertEqual(v["initial"]["mem"],
                         [{"addr": "0x00100100", "bytes": "0000000C"}])
        self.assertEqual(len(v["accesses"]), 1)

    def test_exception_is_an_outcome(self):
        initial, result = self._add_step()
        result.exception = 0x00000700
        result.writes.update({"srr0", "srr1", "msr"})
        result.final.regs.update({"srr0": 0x00100000, "srr1": 0x40000000})
        v = vector.build_vector("x", 0x44000002, "sc", initial, result, reads=set())
        self.assertEqual(v["exception"]["vector"], "0x00000700")
        self.assertEqual(v["exception"]["srr0"], "0x00100000")
        self.assertIsNone(v["exception"]["dar"])  # not written -> null

    def test_values_are_padded_hex_strings(self):
        initial, result = self._add_step()
        v = vector.build_vector("x", 0x7CA32215, "add.", initial, result,
                                reads={"gpr3", "gpr4"})
        self.assertEqual(v["initial"]["gpr"]["3"], "0x00000005")
        self.assertEqual(v["opcode"], "0x7CA32215")


class TestEmit(unittest.TestCase):
    def test_mnemonic_escaping(self):
        self.assertEqual(emit.escape_mnemonic("add"), "add")
        self.assertEqual(emit.escape_mnemonic("addic."), "addic_dot")
        self.assertEqual(emit.escape_mnemonic("stwcx."), "stwcx_dot")
        self.assertEqual(emit.escape_mnemonic("sliq"), "sliq")

    def _prov(self):
        return emit.build_provenance("add.", "smoke", 1, 0xDEAD, "0.1.0",
                                     generated="2026-08-17T00:00:00Z",
                                     allow_dirty=True)

    def test_render_is_valid_json(self):
        text = emit.render(self._prov(), [{"name": "a"}, {"name": "b"}])
        parsed = json.loads(text)
        self.assertEqual(parsed["format"], "1.0")
        self.assertEqual(len(parsed["vectors"]), 2)

    def test_one_vector_per_line(self):
        # The model-bump review diff (CI item 3) depends on this.
        text = emit.render(self._prov(), [{"name": "a"}, {"name": "b"}])
        lines = [l for l in text.split("\n") if l.strip().startswith('{"name"')]
        self.assertEqual(len(lines), 2)

    def test_no_trailing_whitespace_and_final_newline(self):
        text = emit.render(self._prov(), [{"name": "a"}])
        self.assertTrue(text.endswith("}\n"))
        for line in text.split("\n"):
            self.assertEqual(line, line.rstrip())

    def test_empty_vector_list_still_valid(self):
        json.loads(emit.render(self._prov(), []))

    def test_model_choice_marked_non_normative(self):
        prov = emit.build_provenance("add.", "model-choice", 1, 0, "0.1.0",
                                     normative=False, allow_dirty=True)
        self.assertIs(prov["normative"], False)

    def test_normative_tier_marked_true(self):
        # spec/vector.schema.json REQUIRES the key on every file, so a file
        # read in isolation states its own status rather than implying it.
        self.assertIs(self._prov()["normative"], True)

    def test_gzip_round_trip_is_deterministic(self):
        import tempfile
        prov, vecs = self._prov(), [{"name": "a"}]
        with tempfile.TemporaryDirectory() as d:
            a = emit.write_file(Path(d) / "x.json.gz", prov, vecs)
            first = a.read_bytes()
            b = emit.write_file(Path(d) / "y.json.gz", prov, vecs)
            # mtime=0: identical content must produce identical bytes, or every
            # regeneration looks like a change in the model-bump diff.
            self.assertEqual(first, b.read_bytes())
            self.assertEqual(emit.read_file(a)["vectors"], vecs)


class TestSchemaConformance(unittest.TestCase):
    """The emitter and spec/vector.schema.json must not drift apart.

    They are written against the same contract (docs/DECISIONS.md §3) but by
    different hands, so this is the check that the contract actually held.
    Skipped rather than failed where jsonschema is unavailable, since the
    generator's hard dependency set is the standard library only; CI installs
    it so the strong check always runs there.
    """

    def setUp(self):
        try:
            import jsonschema  # noqa: F401
        except ImportError:
            self.skipTest("jsonschema not installed")
        schema_path = Path(__file__).resolve().parents[3] / "spec" / "vector.schema.json"
        if not schema_path.exists():
            self.skipTest("spec/vector.schema.json not present")
        self.schema = json.loads(schema_path.read_text())

    def _validate(self, doc):
        import jsonschema
        jsonschema.validate(doc, self.schema)

    def _doc(self, vec, **prov_kw):
        prov = emit.build_provenance(
            prov_kw.pop("instruction", "add."), prov_kw.pop("tier", "smoke"),
            1, 0xDEAD, "0.1.0", generated="2026-08-17T00:00:00Z",
            allow_dirty=True, **prov_kw,
        )
        return json.loads(emit.render(prov, [vec]))

    def _simple_vector(self):
        init = state.State()
        init.set("gpr3", 5)
        init.set("gpr4", 7)
        init.set("cia", 0x00100000)
        init.set("msr", 0x00001000)
        fin = state.State()
        fin.regs.update({"gpr5": 12, "cr0": 0x4, "nia": 0x00100004})
        res = StepResult(final=fin, writes={"gpr5", "cr0", "nia"},
                         accesses=[Access("fetch", 0x00100000, 4)])
        return vector.build_vector("add. 0001", 0x7CA32215, "add. r5,r3,r4",
                                   init, res, reads={"gpr3", "gpr4", "xer.so"})

    def test_emitted_file_validates(self):
        self._validate(self._doc(self._simple_vector()))

    def test_exception_vector_validates(self):
        init = state.State()
        init.set("cia", 0x00100000)
        init.set("msr", 0x00001000)
        init.set("gpr0", 0)
        fin = state.State()
        fin.regs.update({"nia": 0x00000C00, "srr0": 0x00100004,
                         "srr1": 0x00001000, "msr": 0x00001000})
        res = StepResult(final=fin, writes={"nia", "srr0", "srr1", "msr"},
                         exception=0x00000C00,
                         accesses=[Access("fetch", 0x00100000, 4)])
        v = vector.build_vector("sc 0001", 0x44000002, "sc", init, res,
                                reads={"gpr0"})
        self._validate(self._doc(v, instruction="sc"))

    def test_memory_vector_validates(self):
        init = state.State()
        init.set("cia", 0x00100000)
        init.set("msr", 0x00001000)
        init.set("gpr3", 0x00100100)
        init.write_bytes(0x00100100, b"\x00\x00\x00\x0C")
        fin = state.State()
        fin.regs.update({"gpr6": 12, "nia": 0x00100004})
        res = StepResult(final=fin, writes={"gpr6", "nia"},
                         accesses=[Access("fetch", 0x00100000, 4),
                                   Access("read", 0x00100100, 4)])
        v = vector.build_vector("lwz 0001", 0x80C30000, "lwz r6,0(r3)",
                                init, res, reads={"gpr3"})
        self._validate(self._doc(v, instruction="lwz"))

    def test_model_choice_provenance_validates(self):
        doc = self._doc(self._simple_vector(), tier="model-choice",
                        normative=False)
        self._validate(doc)

    def test_schema_rejects_a_bad_element_name(self):
        import jsonschema
        v = self._simple_vector()
        v["reads"] = ["gpr32"]  # out of range -- must be rejected
        with self.assertRaises(jsonschema.ValidationError):
            self._validate(self._doc(v))

    def test_schema_rejects_unpadded_hex(self):
        import jsonschema
        v = self._simple_vector()
        v["initial"]["gpr"]["3"] = "0x5"
        with self.assertRaises(jsonschema.ValidationError):
            self._validate(self._doc(v))


if __name__ == "__main__":
    unittest.main()
