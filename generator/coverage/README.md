# coverage/

The coverage-closure loop of the coverage-closure design: run candidates through the
**coverage-instrumented** single-step harness, keep a vector only when it
covers a model branch nothing kept so far covers, saturate, re-minimize, store
each kept vector's bitmap, and publish what is still uncovered as a reviewed
work-list.

| file | what it is |
|---|---|
| `closure.py` | the algorithm and the parsers: `parse_branches`, `parse_per_step`, `decode_bitmap`, `parse_accumulated`, `OnlineCover`, `minimize`, `save_bitmaps`/`load_bitmaps`, `write_uncovered_report` |
| `close.py` | the runnable loop: candidates → instrumented harness → per-step bitmaps → set-cover → `UNCOVERED.md` |
| `bitmaps/<tag>.json` | each kept vector's covered branch ids, so the suite can be re-minimized when the model changes without regenerating anything (the coverage-closure design step 4) |
| `UNCOVERED.md` | generated; the reviewed work-list (the coverage-closure design step 5) |
| `tests/data/` | **real** captured harness output, used as the parser fixtures |

## Running it

```sh
# what the shipped smoke tier actually covers
python3 generator/coverage/close.py --smoke 'vectors/smoke/*.json.gz'

# closure over fresh candidates from generate.py's field models
python3 generator/coverage/close.py --generate --count 8 --batch 200

# one instruction, more candidates, no report written
python3 generator/coverage/close.py --instruction fadds --count 500 --no-report

# after a model bump: re-minimize the stored bitmaps, no harness, no regeneration
python3 generator/coverage/close.py --reminimize generator/coverage/bitmaps/smoke.json
```

Needs `powerpc-sail/build/ppc_p601_harness_cov` and
`powerpc-sail/build/harness-cov/model.branches`; build both with
`make -C powerpc-sail harness-cov` (`export PATH=/opt/sail/bin:$PATH`, ~1 min).

## Measured results

Model revision `4ca53ef` (the pinned submodule), measured 2026-08-17.

**The build instruments 4317 locations**: 306 function entries (`F`), 1190
branches (`B`), 2821 branch targets (`T`). Branch targets are the arms — the coverage-closure design's "every guard in every execute clause, both arms" — so they are the
strictest of the three and the one to watch.

| run | candidates | kept online | after `minimize()` | F | B | T | total |
|---|---:|---:|---:|---:|---:|---:|---:|
| `vectors/smoke/` replayed (328 vectors, 56 files) | 328 | 106 | **82** | 141/306 (46.08%) | 577/1190 (48.49%) | 579/2821 (20.52%) | **1297/4317 = 30.04%** |
| `--generate --count 8` (all 187 instructions) | 1475 | 296 | **241** | 176/306 (57.52%) | 729/1190 (61.26%) | 1274/2821 (45.16%) | **2179/4317 = 50.47%** |

Notes on those numbers, because they are easy to over-read:

- The shipped smoke tier is **not yet** the minimized closure set the tier definitions in spec/FORMAT.md
  says it should be. 82 of its 328 vectors carry all of its coverage; the other
  246 add nothing *in branch terms* (they still carry directed data corners,
  which branch coverage is blind to — the boundary-value rationale in generator/values/README.md — so this is not an argument
  for deleting them).
- Neither run saturated. The generated run ran out of candidates (8 per
  instruction), it did not stop for lack of new coverage.
- 138 of the 1475 generated candidates were rejected by the harness
  (`memory-tracking-overflow`, i.e. an access far outside the test window).
  Rejected candidates are never credited with coverage.
- A large part of the residue is unreachable by construction rather than
  missing work: disassembly mappings the harness never invokes, translation
  paths that need `MSR[IT]=DT=1`, the emulator `main()`. `UNCOVERED.md` says
  which is which.

## The coverage output format, as actually emitted

Written against captured output, not against the Sail documentation. The three
artifacts:

### 1. `build/harness-cov/model.branches` — the id ↔ source table

Written once, at model generation time, by `sail -c --c-coverage <file>`. One
line per instrumentable location, ids dense from 0 **within each kind**:

```
F 0, "neq_int", "/opt/sail/.../lib/flow.sail", 78, 26, 78, 48
B 0, "/opt/sail/.../lib/reverse_endianness.sail", 62, 2, 73, 3
T 3, 0, "/opt/sail/.../lib/reverse_endianness.sail", 70, 9, 73, 3
```

- `F <id>, "function name", "file", l1, c1, l2, c2`
- `B <id>, "file", l1, c1, l2, c2`
- `T <branch-id>, <target-id>, "file", l1, c1, l2, c2` — the **second** number
  is the bitmap index; branch-target ids are globally unique, not per-branch.
- `"file"` is **empty** for 884 records (705 of them uncovered by the smoke
  tier): Sail-synthesized bitfield accessors, `undefined_*`, `Mk_*` and mapping
  plumbing have no source location at all. They are real bitmap entries and are
  counted in the 4317.
- Spans are *not* unique: several ids can share one. This is why every branch
  identifier in this package is `<kind><id>` (`B1057`, `T2413`) and never a
  span — keying on spans silently merges distinct obligations and inflates the
  percentage.

### 2. `--coverage-per-step` — the set-cover input

One line per `STEP`, appended by `c/harness_cov.c`:

```
0 F:A81801231400…00 B:1700…00 T:0004…00
```

`<step-index> F:<hex> B:<hex> T:<hex>`. The index is the harness's own step
counter: it restarts at 0 in every process and counts **every** `STEP`,
including one that answered `ERR`, so a caller pairs lines with candidates by
counting steps sent, not steps that succeeded. With `--coverage-branches` the
widths are fixed for the whole run — for this model 78, 298 and 706 hex digits,
i.e. `ceil(306/8)`, `ceil(1190/8)` and `ceil(2821/8)` bytes.

**Bit order — the thing HARNESS.md §6 leaves unspecified.** It says "most
significant nibble of each byte first", which pins how a byte is printed but
not which bit is which id. Measured:

```
byte index  = id // 8    bytes ascending, two hex digits each ("%02X")
bit in byte = id % 8     counted from the LEAST significant bit
```

i.e. `bytes.fromhex(hex)[id >> 3] >> (id & 7) & 1`. This matches
`harness_cov.c`'s `m->run[i >> 3] |= 1u << (i & 7)` and, more usefully, it is
confirmed against output: decoded LSB-first, every id in a per-step bitmap
names a span the same run's accumulated dump also reports; decoded MSB-first,
most do not. `tests/test_closure.py::test_bit_order_is_lsb_first_within_each_byte`
is that measurement, frozen as a test.

### 3. `--coverage-out` — the accumulated dump (cross-check only)

Written at exit in the stock `libsail_coverage` format, one line per location
reached during the *whole process*, spans only, no ids, kind first:

```
B "/opt/sail/.../lib/reverse_endianness.sail", 62, 2, 73, 3
```

It cannot drive set-cover: a global set cannot answer "what did *this* vector
cover?". `close.py` uses it once per batch as a cross-check — every span a
per-step bitmap decodes to must appear here, or the run aborts rather than
report a number it cannot stand behind. Both files come from the same
`bm_set()` calls, so this checks the *decoding*, not the instrumentation.

### Regenerating the test fixtures

```sh
cd generator/coverage/tests/data
../../../../powerpc-sail/build/ppc_p601_harness_cov \
    --coverage-branches ../../../../powerpc-sail/build/harness-cov/model.branches \
    --coverage-per-step coverage.perstep \
    --coverage-out      coverage.acc      < capture.cmds > /dev/null
```

`model.branches` in that directory is the slice of the full table naming the
ids that capture touched (under both bit orders, so the negative half of the
bit-order test still has spans to look up).

## What was wrong in `closure.py` before this milestone

It had been written against a guessed sailcov format and had never seen the
harness. Specifically:

1. **No per-step parser at all.** The only parser handled the accumulated dump
   — the one artifact that cannot answer the set-cover question. The loop it
   supported would have been vacuous.
2. **The `.branches` table did not parse.** Its regex expected `B "file", l1,
   c1[, l2, c2]`; real records lead with an id (`B 0, "file", …`), and `F`
   records carry a function name as well.
3. **`F` records were dropped** from accumulated dumps (the regex allowed only
   `B`/`T`), so a third of the instrumented locations were invisible.
4. **`B` and `T` collapsed into one key.** Spans are not unique across kinds, so
   a covered `B` span silently marked the coincident `T` span covered.
5. **Lexicographic ordering** everywhere (`B1000` before `B2`), which the report
   and the stored bitmaps now avoid via `closure.sort_key`.

`parse_coverage` still exists with its original signature and span-keyed
result: it is what a sailcov consumer expects, and it is all the accumulated
dump can honestly offer. It is not the closure metric.
