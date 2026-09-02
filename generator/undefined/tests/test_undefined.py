"""Tests for the undefined-outputs map and the flat element vocabulary.

The map is correctness-critical in both directions (the three output categories in spec/RUNNING.md): an output
wrongly marked undefined weakens the suite silently, and an output wrongly
marked defined makes vectors fail on correct emulators.  These tests check the
mechanics — well-formed names, predicates that fire on the right conditions,
conservative behaviour when the context is incomplete — and enforce the process
rule that every low-confidence entry is written up in REVIEW.md.
"""

import sys as _sys
from pathlib import Path as _Path
# Make the suite runnable from anywhere, not only from generator/:
# these modules are imported bare (`from values import ...`), so the
# generator directory has to be on sys.path.
_sys.path.insert(0, str(_Path(__file__).resolve().parents[2]))

import os
import unittest

import undefined as U
from undefined import elements as E
from undefined import entries as X


class TestElementVocabulary(unittest.TestCase):
    """DECISIONS §3.2 is the whole vocabulary; nothing else may be emitted."""

    def test_accepts_every_documented_form(self):
        good = (
            ["gpr0", "gpr31", "fpr0", "fpr31", "cr0", "cr7"]
            + ["xer.so", "xer.ov", "xer.ca", "xer.cmpb", "xer.bc"]
            + ["fpscr." + f for f in E.FPSCR_FIELDS]
            + ["cia", "nia", "lr", "ctr", "msr", "srr0", "srr1", "dar", "dsisr"]
            + ["sprg0", "sprg3", "dec", "rtcu", "rtcl", "sdr1", "ear"]
            + ["sr0", "sr15", "batu0", "batu3", "batl0", "batl3"]
            + ["mq", "hid0", "hid1", "iabr", "dabr", "pir", "reservation"]
            + ["mem:0x00100000+4", "mem:0xFFFFFFFF+128"]
        )
        for name in good:
            self.assertTrue(E.is_element(name), name)

    def test_rejects_near_misses(self):
        bad = ("gpr32", "fpr32", "cr8", "sr16", "batu4", "sprg4", "gpr07",
               "xer.foo", "fpscr.fpcc", "fpscr.vxsoft", "fpscr.vxsqrt",
               "GPR0", "mem:0x100000+4", "mem:0x00100000+0", "mem:0x00100000",
               "", "mq1", "reservation.addr")
        for name in bad:
            self.assertFalse(E.is_element(name), name)

    def test_fpcc_is_not_a_name(self):
        """DECISIONS §3.3: fpcc is fprf[3:0] and must never be listed."""
        self.assertNotIn("fpcc", E.FPSCR_FIELDS)

    def test_601_unimplemented_fpscr_bits_have_no_names(self):
        for absent in ("vxsoft", "vxsqrt", "ni"):
            self.assertNotIn(absent, E.FPSCR_FIELDS)

    def test_mem_element_formatting(self):
        self.assertEqual(E.mem_element(0x100000, 4), "mem:0x00100000+4")
        with self.assertRaises(ValueError):
            E.mem_element(1 << 33, 4)
        with self.assertRaises(ValueError):
            E.mem_element(0x100000, 0)

    def test_field_masks(self):
        self.assertEqual(E.field_mask("xer.ca"), 1 << 29)
        self.assertEqual(E.field_mask("fpscr.rn"), 0b11)
        self.assertEqual(E.field_mask("fpscr.fprf"), 0x1F << 12)
        with self.assertRaises(ValueError):
            E.field_mask("gpr3")

    def test_validate_raises_for_junk(self):
        with self.assertRaises(ValueError):
            E.validate("gpr99")


FULL_CTX = {
    "rd": 5, "ra": 3, "rb": 4, "rs": 6,
    "frd": 1, "fra": 2, "frb": 3, "frc": 4,
    "rc": 1, "oe": 1, "lk": 1,
    "ra_value": 0x80000000, "rb_value": 0xFFFFFFFF, "rs_value": 0x12345678,
    "mq_value": 0x00000000,
    "fra_value": 0x3FF0000000000000, "frb_value": 0x7FF8000000000000,
    "frc_value": 0x3FF0000000000000, "frs_value": 0x0000000000000001,
    "xer_bc": 5, "xer_cmpb": 0x41,
    "spr": 25, "ea": 0x00100004, "exception": "alignment",
    "fpscr_ve": 0, "lscbx_match": 0, "single": True,
}


class TestEntryHygiene(unittest.TestCase):

    def test_entry_ids_are_unique(self):
        ids = [e.id for e in U.ENTRIES]
        self.assertEqual(len(ids), len(set(ids)))

    def test_every_entry_cites_the_manual_and_the_model(self):
        for e in U.ENTRIES:
            self.assertIn("MPC601UM", e.citation, e.id)
            self.assertIn("model/", e.citation, e.id)

    def test_every_entry_records_the_model_behaviour_and_a_condition(self):
        for e in U.ENTRIES:
            self.assertGreater(len(e.model_behaviour), 20, e.id)
            self.assertGreater(len(e.condition), 5, e.id)

    def test_confidence_is_from_the_documented_set(self):
        for e in U.ENTRIES:
            self.assertIn(e.confidence, (X.CERTAIN, X.LIKELY, X.REVIEW), e.id)

    def test_every_entry_resolves_to_well_formed_element_names(self):
        for e in U.ENTRIES:
            ctx = dict(FULL_CTX)
            ctx["mnemonic"] = e.mnemonics[0]
            for name in e.resolve(ctx):
                self.assertTrue(E.is_element(name),
                                "%s produced a non-canonical name %r" % (e.id, name))

    def test_bit_masks_are_32_bit(self):
        for e in U.ENTRIES:
            if e.bit_mask is not None:
                self.assertTrue(0 < e.bit_mask <= 0xFFFFFFFF, e.id)

    def test_defined_by_601_entries_are_documented(self):
        for d in U.DEFINED_BY_601:
            for key in ("id", "mnemonics", "element", "architecture", "p601",
                        "citation", "why_not_marked"):
                self.assertIn(key, d)
                self.assertTrue(d[key], "%s: empty %s" % (d.get("id"), key))


class TestMQ(unittest.TestCase):
    """The flagship case: MQ is undefined after every multiply and divide."""

    def test_all_six_instructions_mark_mq(self):
        ctx = {"rd": 4, "rc": 0, "ra_value": 100, "rb_value": 7}
        for m in ("mulli", "mullw", "mullw.", "mullwo", "mullwo.",
                  "mulhw", "mulhw.", "mulhwu", "mulhwu.",
                  "divw", "divw.", "divwo", "divwo.",
                  "divwu", "divwu.", "divwuo", "divwuo."):
            self.assertIn("mq", U.undefined_outputs(m, ctx),
                          "%s must mark MQ undefined" % m)

    def test_mq_needs_no_context(self):
        self.assertEqual(U.undefined_outputs("mulli"), ["mq"])

    def test_instructions_that_do_not_touch_mq_are_untouched(self):
        for m in ("add", "add.", "addo.", "or", "rlwinm", "lwz"):
            self.assertEqual(U.undefined_outputs(m, {}), [])


class TestDivides(unittest.TestCase):

    def test_divw_overflow_marks_quotient_and_cr0(self):
        got = U.undefined_outputs("divwo.", {"ra_value": 0x80000000,
                                             "rb_value": 0xFFFFFFFF,
                                             "rd": 7, "rc": 1})
        self.assertIn("gpr7", got)
        self.assertIn("cr0", got)
        self.assertIn("mq", got)

    def test_divw_by_zero_marks_quotient(self):
        got = U.undefined_outputs("divw", {"ra_value": 1, "rb_value": 0,
                                           "rd": 7, "rc": 0})
        self.assertIn("gpr7", got)
        self.assertNotIn("cr0", got)

    def test_divw_ordinary_division_marks_only_mq(self):
        got = U.undefined_outputs("divw.", {"ra_value": 100, "rb_value": 7,
                                            "rd": 7, "rc": 1})
        self.assertEqual(got, ["mq"])

    def test_xer_overflow_is_never_marked(self):
        """OV/SO are architecturally DEFINED even on the undefined divides."""
        got = U.undefined_outputs("divwo.", {"ra_value": 5, "rb_value": 0,
                                             "rd": 7, "rc": 1})
        self.assertNotIn("xer.ov", got)
        self.assertNotIn("xer.so", got)

    def test_divwu_only_by_zero(self):
        base = {"rd": 3, "rc": 0}
        self.assertIn("gpr3", U.undefined_outputs("divwu", dict(base, ra_value=1,
                                                                rb_value=0)))
        self.assertEqual(U.undefined_outputs("divwu", dict(base,
                                                           ra_value=0x80000000,
                                                           rb_value=0xFFFFFFFF)),
                         ["mq"])

    def test_power_divide_defined_overflow_is_not_marked(self):
        """-2^31 / -1 is the ONE overflow the manual defines."""
        ctx = {"ra_value": 0xFFFFFFFF, "mq_value": 0x80000000,
               "rb_value": 0xFFFFFFFF, "rd": 4, "rc": 1}
        self.assertEqual(U.undefined_outputs("div", ctx), [])

    def test_power_divide_other_overflow_is_marked(self):
        ctx = {"ra_value": 0x00000001, "mq_value": 0x00000000,
               "rb_value": 0x00000001, "rd": 4, "rc": 1}
        got = U.undefined_outputs("div", ctx)
        self.assertEqual(set(got), {"gpr4", "mq", "cr0"})

    def test_power_divide_by_zero_is_marked(self):
        ctx = {"ra_value": 0, "mq_value": 5, "rb_value": 0, "rd": 4, "rc": 0}
        self.assertEqual(set(U.undefined_outputs("divs", ctx)), {"gpr4", "mq"})

    def test_divs_uses_the_32_bit_dividend(self):
        """divs divides rA alone, so MQ must not change the outcome."""
        ok = {"ra_value": 100, "mq_value": 0xFFFFFFFF, "rb_value": 7,
              "rd": 4, "rc": 0}
        self.assertEqual(U.undefined_outputs("divs", ok), [])


class TestConditionalEntries(unittest.TestCase):

    def test_mcrf_only_when_lk_is_set(self):
        self.assertEqual(U.undefined_outputs("mcrf", {"lk": 0}), [])
        self.assertEqual(U.undefined_outputs("mcrf", {"lk": 1}), ["lr"])

    def test_lscbx_partial_register(self):
        got = U.undefined_outputs("lscbx", {"rd": 30, "xer_bc": 5,
                                            "lscbx_match": None})
        self.assertIn("gpr31", got)          # rD=30, two registers, second partial

    def test_lscbx_register_sequence_wraps_past_r31(self):
        got = U.undefined_outputs("lscbx", {"rd": 31, "xer_bc": 5,
                                            "lscbx_match": None})
        self.assertIn("gpr0", got)

    def test_lscbx_after_match(self):
        got = U.undefined_outputs("lscbx", {"rd": 10, "xer_bc": 12,
                                            "lscbx_match": 2})
        self.assertIn("gpr11", got)
        self.assertIn("gpr12", got)
        self.assertNotIn("gpr10", got)       # the matched register is defined

    def test_lscbx_zero_count_marks_cr0(self):
        self.assertEqual(U.undefined_outputs("lscbx.", {"rd": 4, "xer_bc": 0}),
                         ["cr0"])

    def test_clcs_defined_query_is_not_marked(self):
        self.assertEqual(U.undefined_outputs("clcs", {"ra": 0b01100, "rd": 3}), [])

    def test_clcs_other_query_is_marked(self):
        self.assertEqual(U.undefined_outputs("clcs", {"ra": 0b00000, "rd": 3}),
                         ["gpr3"])

    def test_clcs_rc_form_always_marks_cr0(self):
        got = U.undefined_outputs("clcs.", {"ra": 0b01100, "rd": 3})
        self.assertEqual(got, ["cr0"])

    def test_fctiw_fprf(self):
        one = 0x3FF0000000000000
        self.assertEqual(U.undefined_outputs("fctiw", {"frb_value": one,
                                                       "fpscr_ve": 0}),
                         ["fpscr.fprf"])
        # Trap-enabled invalid operation: FPRF is defined there.
        nan = 0x7FF8000000000000
        self.assertEqual(U.undefined_outputs("fctiwz", {"frb_value": nan,
                                                        "fpscr_ve": 1}), [])

    def test_spr_entries_fire_only_for_their_spr(self):
        self.assertEqual(U.undefined_outputs("mtspr", {"spr": 25}), ["sdr1"])
        self.assertEqual(U.undefined_outputs("mtspr", {"spr": 1008}), ["hid0"])
        self.assertEqual(U.undefined_outputs("mtspr", {"spr": 1023}), ["pir"])
        self.assertEqual(U.undefined_outputs("mtspr", {"spr": 8}), [])   # LR
        self.assertEqual(U.undefined_outputs("mfspr", {"spr": 25, "rd": 9}),
                         ["gpr9"])

    def test_dcbz_only_on_an_alignment_exception(self):
        self.assertEqual(U.undefined_outputs("dcbz", {"exception": None}), [])
        self.assertEqual(U.undefined_outputs("dcbz", {"exception": "alignment"}),
                         ["dsisr"])

    def test_stfs_below_single_range(self):
        tiny = 0x0000000000000001          # smallest double subnormal
        got = U.undefined_outputs("stfs", {"frs_value": tiny, "ea": 0x00100010})
        self.assertEqual(got, ["mem:0x00100010+4"])
        one = 0x3FF0000000000000
        self.assertEqual(U.undefined_outputs("stfs", {"frs_value": one,
                                                      "ea": 0x00100010}), [])

    def test_single_precision_non_representable_operand(self):
        needs_53_bits = 0x3FF0000000000001
        got = U.undefined_outputs("fadds", {"fra_value": needs_53_bits,
                                            "frb_value": 0x3FF0000000000000,
                                            "frd": 2})
        self.assertIn("fpr2", got)
        self.assertIn("fpscr.fprf", got)
        ok = U.undefined_outputs("fadds", {"fra_value": 0x3FF0000000000000,
                                           "frb_value": 0x4000000000000000,
                                           "frd": 2})
        self.assertEqual(ok, [])

    def test_lwarx_misaligned_within_a_page(self):
        ctx = {"ea": 0x00100002, "rd": 6, "core": "p601", "msr_dt": 0}
        got = U.undefined_outputs("lwarx", ctx)
        self.assertIn("gpr6", got)
        self.assertIn("reservation", got)
        self.assertEqual(
            U.undefined_outputs("lwarx", dict(ctx, ea=0x00100004)), [])

    def test_stwcx_misaligned_marks_memory_and_cr0(self):
        got = U.undefined_outputs(
            "stwcx.", {"ea": 0x00100002, "rd": 6, "core": "p601", "msr_dt": 0})
        self.assertIn("mem:0x00100002+4", got)
        self.assertIn("cr0", got)

    def test_misaligned_crossing_256m_is_a_defined_fault(self):
        """A 256 MB crossing takes the alignment exception with translation
        on OR off (MPC601UM §5.4.6.1.1) -- a defined outcome, never marked.
        The externally reported reservation-less stwcx. at 0xFFFFFFFE (a
        crossing, via the 4 GB wrap) was wrongly left asserting cr0 by the
        old page-crossing-only predicate."""
        for dt in (0, 1):
            ctx = {"ea": 0xFFFFFFFE, "rd": 6, "core": "p601", "msr_dt": dt}
            self.assertEqual(U.undefined_outputs("stwcx.", ctx), [], dt)
        ctx = {"ea": 0x0FFFFFFE, "rd": 6, "core": "p601", "msr_dt": 0}
        self.assertEqual(U.undefined_outputs("lwarx", ctx), [])

    def test_misaligned_page_crossing_depends_on_translation(self):
        """A 4 KB crossing is only an alignment exception under page
        translation (§5.4.6.1.4); with MSR[DT] = 0 there are no pages and
        the misalignment is plain undefined."""
        ctx = {"ea": 0x00100FFE, "rd": 6, "core": "p601", "msr_dt": 0}
        self.assertIn("gpr6", U.undefined_outputs("lwarx", ctx))
        self.assertEqual(
            U.undefined_outputs("lwarx", dict(ctx, msr_dt=1)), [])

    def test_misaligned_on_a_later_core_is_a_defined_fault(self):
        """Every post-601 core faults a misaligned lwarx/stwcx. outright
        (§4.5.6 in each manual), so nothing is undefined there."""
        for core in ("p603", "p604", "p604e", "p750"):
            ctx = {"ea": 0x00100002, "rd": 6, "core": core, "msr_dt": 0}
            self.assertEqual(U.undefined_outputs("lwarx", ctx), [], core)
            self.assertEqual(U.undefined_outputs("stwcx.", ctx), [], core)


class TestConservativeBehaviour(unittest.TestCase):

    def test_missing_context_marks_the_output(self):
        """Unevaluable condition => mark it: the safe direction (the three output categories in spec/RUNNING.md)."""
        got = U.undefined_outputs("divw.", {"rd": 7, "rc": 1})   # no operand values
        self.assertIn("gpr7", got)

    def test_explain_flags_the_conservative_decision(self):
        applied = U.explain("divw.", {"rd": 7, "rc": 1})
        conservative = [a for a in applied if a.conservative]
        self.assertTrue(conservative)
        self.assertEqual(conservative[0].entry.id, "divw_undefined_quotient")

    def test_explain_carries_the_citation(self):
        applied = U.explain("mulli", {})
        self.assertEqual(len(applied), 1)
        self.assertIn("Tables 2-6/2-7", applied[0].entry.citation)

    def test_missing_element_field_is_a_hard_error(self):
        """A missing *register number* is a generator bug, not a condition."""
        with self.assertRaises(U.MissingContext):
            U.undefined_outputs("divw", {"ra_value": 1, "rb_value": 0, "rc": 0})


class TestBitMasks(unittest.TestCase):

    def test_sdr1_mask_is_manual_bits_16_to_22(self):
        masks = U.undefined_bit_masks("mtspr", {"spr": 25})
        self.assertEqual(masks["sdr1"], 0x0000FE00)

    def test_whole_element_is_none(self):
        masks = U.undefined_bit_masks("mulli", {})
        self.assertIsNone(masks["mq"])

    def test_dcbz_dsisr_mask_is_manual_bits_22_to_26(self):
        masks = U.undefined_bit_masks("dcbz", {"exception": "alignment"})
        self.assertEqual(masks["dsisr"], 0x000003E0)


class TestReviewList(unittest.TestCase):
    """Process rule: nothing uncertain is left un-reviewed."""

    REVIEW = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                          "REVIEW.md")

    def test_review_file_exists(self):
        self.assertTrue(os.path.exists(self.REVIEW))

    def test_every_uncertain_entry_appears_in_the_review_list(self):
        with open(self.REVIEW) as fh:
            text = fh.read()
        for e in U.ENTRIES:
            if e.confidence in (X.LIKELY, X.REVIEW):
                self.assertIn(e.id, text,
                              "%s is %s but is not written up in REVIEW.md"
                              % (e.id, e.confidence))

    def test_every_defined_by_601_judgement_appears_too(self):
        with open(self.REVIEW) as fh:
            text = fh.read()
        for d in U.DEFINED_BY_601:
            self.assertIn(d["id"], text,
                          "%s is a judgement call and must be reviewable" % d["id"])


class TestSummary(unittest.TestCase):

    def test_summary_is_consistent(self):
        s = U.summary()
        self.assertEqual(s["entries"], len(U.ENTRIES))
        self.assertEqual(s["mnemonics"], len(U.mnemonics()))
        self.assertEqual(sum(v for k, v in s.items() if k.startswith("confidence_")),
                         len(U.ENTRIES))


if __name__ == "__main__":
    unittest.main()
