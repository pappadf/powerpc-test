"""Unit tests for the coverage-closure loop.

Run:  python3 -m unittest discover -s generator/coverage/tests -t .
"""

import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from coverage import closure  # noqa: E402


def cv(vid, branches):
    return closure.CoveredVector(vid, set(branches))


class TestOnlineCover(unittest.TestCase):
    def test_keeps_only_vectors_adding_coverage(self):
        oc = closure.OnlineCover()
        self.assertTrue(oc.offer(cv("v1", "ab")))
        self.assertFalse(oc.offer(cv("v2", "a")))    # subset, adds nothing
        self.assertTrue(oc.offer(cv("v3", "bc")))    # adds c
        self.assertFalse(oc.offer(cv("v4", "abc")))  # all already covered
        self.assertEqual([k.vector_id for k in oc.kept], ["v1", "v3"])
        self.assertEqual(oc.covered, set("abc"))
        self.assertEqual((oc.considered, oc.discarded), (4, 2))

    def test_saturation_needs_a_dry_streak(self):
        oc = closure.OnlineCover()
        oc.offer(cv("v1", "a"))
        self.assertFalse(oc.saturated(window=3))
        for i in range(3):
            oc.offer(cv(f"d{i}", "a"))  # all discarded
        self.assertTrue(oc.saturated(window=3))

    def test_saturation_resets_on_a_keep(self):
        oc = closure.OnlineCover()
        oc.offer(cv("v1", "a"))
        oc.offer(cv("d0", "a"))
        oc.offer(cv("d1", "a"))
        oc.offer(cv("v2", "b"))  # keeps -> streak resets
        self.assertFalse(oc.saturated(window=3))


class TestMinimize(unittest.TestCase):
    def test_superset_vector_replaces_several(self):
        result = closure.minimize([cv("v1", "ab"), cv("v3", "bc"), cv("v4", "abc")])
        self.assertEqual([c.vector_id for c in result], ["v4"])

    def test_keeps_what_is_genuinely_needed(self):
        result = closure.minimize([cv("v1", "ab"), cv("v3", "cd")])
        self.assertEqual([c.vector_id for c in result], ["v1", "v3"])

    def test_preserves_total_coverage(self):
        kept = [cv("v1", "ab"), cv("v2", "bc"), cv("v3", "cd"), cv("v4", "abcd")]
        before = closure.total_branches([c.branches for c in kept])
        after = closure.total_branches([c.branches for c in closure.minimize(kept)])
        self.assertEqual(before, after)

    def test_deterministic(self):
        kept = [cv("v1", "ab"), cv("v2", "ab"), cv("v3", "bc")]
        runs = {tuple(c.vector_id for c in closure.minimize(kept)) for _ in range(10)}
        self.assertEqual(len(runs), 1)

    def test_empty(self):
        self.assertEqual(closure.minimize([]), [])


class TestBitmapPersistence(unittest.TestCase):
    def test_round_trip(self):
        kept = [cv("v1", "ab"), cv("v2", "cd")]
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "bitmaps.json"
            closure.save_bitmaps(p, kept)
            back = closure.load_bitmaps(p)
        self.assertEqual([c.vector_id for c in back], ["v1", "v2"])
        self.assertEqual(back[0].branches, set("ab"))


class TestCoverageParsing(unittest.TestCase):
    def test_parses_a_branch_record(self):
        got = closure.parse_coverage('B "model/ppc_insts_int.sail", 42, 7, 42, 19')
        self.assertEqual(got, {"model/ppc_insts_int.sail:42:7:42:19"})

    def test_ignores_comments_and_noise(self):
        self.assertEqual(closure.parse_coverage("# comment\n\nnot a record\n"), set())

    def test_deduplicates(self):
        text = 'B "f.sail", 1, 2\nB "f.sail", 1, 2\n'
        self.assertEqual(len(closure.parse_coverage(text)), 1)


DATA = Path(__file__).resolve().parent / "data"


class TestRealCoverageFormat(unittest.TestCase):
    """Parsing tested against captured output, never against a guessed format.

    `data/` holds one real run of `powerpc-sail/build/ppc_p601_harness_cov`:
    the commands (`capture.cmds`), its `--coverage-per-step` bitmaps, its
    `--coverage-out` accumulated dump, and the slice of the model's
    `.branches` table naming the ids that run touched. The recipe for
    regenerating them is in ../README.md.
    """

    @classmethod
    def setUpClass(cls):
        cls.branches = closure.parse_branches((DATA / "model.branches").read_text())
        cls.per_step = closure.parse_per_step((DATA / "coverage.perstep").read_text())
        cls.accumulated = closure.parse_accumulated((DATA / "coverage.acc").read_text())

    def test_branches_records_carry_ids_names_and_spans(self):
        f_records = [l for l in self.branches.values() if l.kind == "F"]
        t_records = [l for l in self.branches.values() if l.kind == "T"]
        self.assertTrue(all(l.name for l in f_records))       # F records name the function
        self.assertTrue(all(l.branch_id >= 0 for l in t_records))  # T records own a branch
        self.assertTrue(all(l.key == f"{l.kind}{l.id}" for l in self.branches.values()))

    def test_one_line_per_step_indexed_from_zero(self):
        self.assertEqual([index for index, _ in self.per_step], [0, 1, 2])
        for _index, keys in self.per_step:
            self.assertTrue(keys)

    def test_bit_order_is_lsb_first_within_each_byte(self):
        """The measurement HARNESS.md §6 leaves unspecified.

        Decoded LSB-first, every id in a per-step bitmap names a span the same
        run's accumulated dump also reports. Decoded MSB-first it does not --
        which is what makes this a test and not a restatement of the code.
        """
        line = (DATA / "coverage.perstep").read_text().splitlines()[0]
        _, _, rest = line.partition(" ")
        hexes = dict(part.split(":", 1) for part in rest.split())

        def spans(decode):
            out = set()
            for kind, hex_text in hexes.items():
                for key in decode(kind, hex_text):
                    loc = self.branches.get(key)
                    if loc:
                        out.add((loc.kind, loc.span))
            return out

        def msb_first(kind, hex_text):
            raw = bytes.fromhex(hex_text)
            return {f"{kind}{i * 8 + bit}"
                    for i, byte in enumerate(raw) for bit in range(8)
                    if byte >> (7 - bit) & 1}

        accumulated = {(kind, span)
                       for kind, spans_ in self.accumulated.items() for span in spans_}
        lsb = spans(closure.decode_bitmap)
        self.assertTrue(lsb)
        self.assertEqual(lsb - accumulated, set())
        self.assertTrue(msb_first("B", hexes["B"]))
        self.assertTrue(spans(msb_first) - accumulated)

    def test_per_step_union_is_contained_in_the_accumulated_dump(self):
        union = set()
        for _index, keys in self.per_step:
            union |= keys
        spans = {(self.branches[k].kind, self.branches[k].span)
                 for k in union if k in self.branches}
        accumulated = {(kind, span)
                       for kind, spans_ in self.accumulated.items() for span in spans_}
        self.assertTrue(spans)
        self.assertEqual(spans - accumulated, set())

    def test_steps_differ_from_one_another(self):
        """Per-step bitmaps are per step, not a running total.

        If they were cumulative -- the stock libsail_coverage behaviour -- each
        step would be a superset of the last and set-cover would keep exactly
        one vector. Three different instructions must produce three sets none
        of which contains the next.
        """
        sets = [keys for _index, keys in self.per_step]
        self.assertTrue(sets[1] - sets[0])
        self.assertTrue(sets[0] - sets[1])
        self.assertTrue(sets[2] - sets[1])

    def test_kinds_can_be_selected(self):
        only_b = closure.parse_per_step((DATA / "coverage.perstep").read_text(), ("B",))
        self.assertTrue(all(k.startswith("B") for _i, keys in only_b for k in keys))

    def test_accumulated_dump_keeps_kinds_apart(self):
        # A B span and a T span can coincide; collapsing them (as the
        # kind-agnostic parse_coverage does) loses coverage obligations.
        self.assertTrue(self.accumulated["B"] & self.accumulated["T"])
        self.assertLess(len(closure.parse_coverage((DATA / "coverage.acc").read_text())),
                        sum(len(v) for v in self.accumulated.values()))

    def test_rejects_an_unparseable_per_step_line(self):
        with self.assertRaises(ValueError):
            closure.parse_per_step("0 F:00 B:00\n")


class TestBranchKeyHelpers(unittest.TestCase):
    def test_sort_is_numeric_within_a_kind(self):
        got = sorted(["B10", "B2", "T1", "F3"], key=closure.sort_key)
        self.assertEqual(got, ["F3", "B2", "B10", "T1"])

    def test_compress_ids_makes_runs(self):
        self.assertEqual(closure.compress_ids(["B1", "B2", "B3", "B7", "T4"]),
                         "B1-B3, B7, T4")

    def test_compress_ids_caps_the_display_not_the_count(self):
        got = closure.compress_ids([f"B{2 * i}" for i in range(20)], max_ranges=3)
        self.assertIn("(+17 more)", got)


class TestUncoveredReport(unittest.TestCase):
    def test_lists_missing_with_notes(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "UNCOVERED.md"
            n = closure.write_uncovered_report(
                p, reachable=set("abcde"), covered=set("abc"),
                notes={"d": "unreachable: no TLB modelled"},
            )
            text = p.read_text()
        self.assertEqual(n, 2)
        self.assertIn("unreachable: no TLB modelled", text)
        self.assertIn("UNREVIEWED", text)  # 'e' has no note yet

    def test_grouped_rows_account_for_every_branch(self):
        loc = closure.Location("B", 7, "model/ppc_insts_int.sail", 1, 2, 3, 4)
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "UNCOVERED.md"
            n = closure.write_uncovered_report(
                p, reachable={"B7", "B8"}, covered={"B8"},
                notes={"B7": "instruction `lswx` has no vectors in this tier"},
                locations={"B7": loc}, grouped=True,
            )
            text = p.read_text()
        self.assertEqual(n, 1)
        self.assertIn("| 1 | instruction `lswx` has no vectors in this tier "
                      "| `ppc_insts_int.sail` | B7 |", text)

    def test_complete_closure_says_so(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "UNCOVERED.md"
            n = closure.write_uncovered_report(p, set("abc"), set("abc"))
            self.assertEqual(n, 0)
            self.assertIn("closure complete", p.read_text())


if __name__ == "__main__":
    unittest.main()
