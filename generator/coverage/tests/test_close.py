"""Tests for the closure loop's source attribution (the coverage-closure design step 5).

The loop itself needs the instrumented harness, which not every checkout has
built; what is tested here is everything around it that is pure parsing --
turning a `.branches` record into a reviewable statement about the model. The
inputs are the real model sources in the pinned submodule, so a test that
cannot find them skips rather than pretending.

Run:  python3 -m unittest discover -s generator/coverage/tests -t .
"""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from generator.coverage import close  # noqa: E402
from generator.coverage.closure import Location  # noqa: E402

MODEL = close.REPO / "powerpc-sail" / "model"


def loc(kind, ident, file, line, name=""):
    return Location(kind, ident, file, line, 0, line, 0, name=name)


@unittest.skipUnless(MODEL.exists(), "powerpc-sail submodule sources not checked out")
class TestDefinitionIndex(unittest.TestCase):
    def test_execute_clauses_carry_the_ast_constructor(self):
        defs = dict(close._definition_index("model/ppc_insts_int.sail"))
        self.assertEqual(defs[40], "execute ADDI")

    def test_encdec_clauses_look_across_the_line_break(self):
        # `mapping clause encdec =` puts the constructor on the next line;
        # without following it every decode gap reads as the same anonymous
        # `encdec`, which is not a work item anyone can act on.
        defs = dict(close._definition_index("model/ppc_insts_int.sail"))
        self.assertEqual(defs[37], "encdec ADDI")

    def test_spr_clauses_carry_the_spr_the_comment_names(self):
        defs = dict(close._definition_index("model/ppc_sprs.sail"))
        self.assertEqual(defs[43], "read_spr (1 XER)")

    def test_enclosing_definition_is_the_last_one_before_the_line(self):
        att = close.Attributor(set())
        where = att.enclosing(loc("B", 1, "model/ppc_insts_int.sail", 45))
        self.assertEqual(where, "execute ADDI")

    def test_unknown_file_degrades_instead_of_raising(self):
        self.assertEqual(close._definition_index("model/does_not_exist.sail"), [])


class TestAttribution(unittest.TestCase):
    def setUp(self):
        self.att = close.Attributor({"add", "lwz"})

    def test_records_without_a_source_location_are_generated_code(self):
        note = self.att.note(loc("F", 20, "", 1, name="Mk_Xer"))
        self.assertIn("Sail-generated", note)
        self.assertIn("Mk_Xer", note)

    def test_translation_paths_cite_the_core_tier_rule(self):
        note = self.att.note(loc("B", 1, "model/ppc_mmu.sail", 10))
        self.assertIn("MSR[IT]=DT=0", note)
        # Assert the *reason*, not a section number: the note has to say why
        # this is unreachable and where it belongs instead, and that has to
        # survive documents being renumbered or replaced.
        self.assertIn("core vectors", note)
        self.assertIn("mmu/", note)

    def test_disassembly_is_unreachable_with_tracing_off(self):
        note = self.att.note(loc("T", 1, "model/ppc_assembly.sail", 96))
        self.assertIn("tracing", note)

    def test_an_instruction_file_with_no_enclosing_clause_is_a_helper(self):
        note = self.att.note(loc("B", 1, "model/ppc_insts_loadstore.sail", 5))
        self.assertIn("helper", note)

    def test_tier_membership_decides_the_wording(self):
        att = close.Attributor({"add"})
        att._defs["model/ppc_insts_int.sail"] = [(1, "execute ADD"), (2, "execute LSWX")]
        covered_inst = att.note(loc("B", 1, "model/ppc_insts_int.sail", 1))
        missing_inst = att.note(loc("B", 2, "model/ppc_insts_int.sail", 2))
        self.assertIn("path inside `add`", covered_inst)
        self.assertIn("instruction `lswx` has no vectors", missing_inst)

    def test_unattributable_locations_stay_unreviewed(self):
        # Honesty over coverage of the notes column: a rule that guessed here
        # would make the work-list read as reviewed when it is not.
        note = self.att.note(loc("B", 1, "model/ppc_regs.sail", 999))
        self.assertTrue(note.startswith("UNREVIEWED"))


if __name__ == "__main__":
    unittest.main()
