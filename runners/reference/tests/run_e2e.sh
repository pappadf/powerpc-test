#!/bin/sh
# run_e2e.sh — end-to-end tests of the ppc-runner binary.
#
# Covers: --dry-run over the sample vectors (must pass), gzip loading, the
# spec's own example files, deliberate corruption via --fault (must fail
# naming the right element), malformed vector rejection, the sail wire
# protocol against a mock harness, determinism of --seed, the verdict
# vocabulary, the exit-code contract, and the JSON report shape.
#
# POSIX sh; no bashisms.

set -u

here=$(dirname "$0")
cd "$here/.." || exit 1
RUNNER=./ppc-runner
TMP=tests/tmp
rm -rf "$TMP"
mkdir -p "$TMP"

pass=0
fail=0

ok() { pass=$((pass + 1)); }
bad() {
    fail=$((fail + 1))
    printf '  not ok: %s\n' "$1"
    if [ -n "${2:-}" ]; then
        printf '    output: %s\n' "$2"
    fi
}

# expect_status <expected> <description> -- <command...>
expect_status() {
    want=$1
    desc=$2
    shift 3
    out=$("$@" 2>&1)
    got=$?
    if [ "$got" -eq "$want" ]; then
        ok
    else
        bad "$desc: expected exit $want, got $got" "$out"
    fi
}

# expect_output <substring> <description> -- <command...>
expect_output() {
    want=$1
    desc=$2
    shift 3
    out=$("$@" 2>&1)
    case "$out" in
        *"$want"*) ok ;;
        *) bad "$desc: output did not contain '$want'" "$out" ;;
    esac
}

echo "--- e2e: sample vectors under --dry-run"
expect_status 0 "sample vectors pass" -- \
    $RUNNER --dry-run tests/vectors/sample.json
expect_status 0 "whole directory passes" -- \
    $RUNNER --dry-run tests/vectors
expect_status 0 "many replays pass" -- \
    $RUNNER --dry-run --replays 20 --seed 0xDEADBEEF tests/vectors
expect_status 0 "randomization off still passes" -- \
    $RUNNER --dry-run --no-randomize tests/vectors
expect_status 0 "memory fill off still passes" -- \
    $RUNNER --dry-run --mem-fill 0 tests/vectors
expect_status 0 "full-window memory fill still passes" -- \
    $RUNNER --dry-run --mem-fill all tests/vectors

echo "--- e2e: the spec's own example files"
# spec/examples/invalid-hex-width.json breaks an *emitter* rule (FORMAT.md §2
# padding).  A reader is required to tolerate that, so the runner accepts it
# by default and rejects it under --strict.  Everything else marked invalid is
# a reader-level error.
if [ -d ../../spec/examples ]; then
    for f in ../../spec/examples/*.json; do
        case "$f" in
            */invalid-hex-width.json) want=0 ;;
            */invalid-*)              want=3 ;;
            *)                        want=0 ;;
        esac
        out=$($RUNNER --dry-run "$f" 2>&1)
        st=$?
        if [ "$st" -eq "$want" ]; then
            ok
        else
            bad "spec example $f: expected exit $want, got $st" "$out"
        fi
    done
    expect_status 3 "--strict rejects an unpadded hex value" -- \
        $RUNNER --dry-run --strict ../../spec/examples/invalid-hex-width.json
    expect_status 0 "--strict accepts the valid examples" -- \
        $RUNNER --dry-run --strict ../../spec/examples/add.json \
            ../../spec/examples/lwz.json ../../spec/examples/sc.json \
            ../../spec/examples/stwcx_dot.json
else
    echo "  (skipped: spec/examples not present)"
fi

echo "--- e2e: gzip loading"
gzip -9 -c tests/vectors/sample.json > "$TMP/sample.json.gz"
expect_status 0 ".json.gz loads" -- $RUNNER --dry-run "$TMP/sample.json.gz"
expect_output "vectors 7" ".json.gz sees all 7 vectors" -- \
    $RUNNER --dry-run "$TMP/sample.json.gz"

echo "--- e2e: --filter"
expect_output "vectors 7" "filter by provenance instruction" -- \
    $RUNNER --dry-run --filter sample tests/vectors
expect_output "vectors 1" "filter by file stem" -- \
    $RUNNER --dry-run --filter timing tests/vectors
expect_output "vectors 0" "filter that matches nothing" -- \
    $RUNNER --dry-run --filter nosuchthing tests/vectors

echo "--- e2e: --skip-timing"
expect_output "skip 1" "timing vectors are skipped, not passed" -- \
    $RUNNER --dry-run --skip-timing tests/vectors
expect_status 0 "skipping does not fail the run" -- \
    $RUNNER --dry-run --skip-timing tests/vectors

echo "--- e2e: deliberate corruption reports the first differing element"
# A register the vector specifies.
expect_status 1 "corrupt gpr5 fails" -- \
    $RUNNER --dry-run --fault gpr5=0x0000000D tests/vectors/sample.json
expect_output "first difference: gpr5 (specified) expected 0x0000000C observed 0x0000000D" \
    "corrupt gpr5 names gpr5" -- \
    $RUNNER --dry-run --fault gpr5=0x0000000D tests/vectors/sample.json
expect_output "1 element differ in total" "one difference is counted as one" -- \
    $RUNNER --dry-run --fault gpr5=0x0000000D --replays 1 \
        tests/vectors/sample.json
# A register the vector does not mention: caught by the unchanged rule.
expect_output "first difference: gpr9 (unchanged)" \
    "stray gpr9 write is caught" -- \
    $RUNNER --dry-run --no-randomize --fault gpr9=0x00000001 \
        tests/vectors/sample.json
# A sub-register field.
expect_output "first difference: cr0 (specified) expected 0x4 observed 0x8" \
    "corrupt cr0 names cr0" -- \
    $RUNNER --dry-run --fault cr0=0x8 tests/vectors/sample.json
expect_output "first difference: xer.ca (unchanged)" \
    "stray xer.ca write is caught" -- \
    $RUNNER --dry-run --no-randomize --fault xer.ca=0x1 \
        tests/vectors/sample.json
expect_output "first difference: fpscr.fprf (specified) expected 0x04 observed 0x1F" \
    "corrupt fpscr.fprf names the field, not the word" -- \
    $RUNNER --dry-run --fault fpscr.fprf=0x1F tests/vectors/sample.json
# The exception outcome, compared as ordinary state.
expect_output "first difference: srr0 (specified) expected 0x00100004" \
    "corrupt srr0 of an sc vector names srr0" -- \
    $RUNNER --dry-run --fault srr0=0x00000000 tests/vectors/sample.json
expect_output "first difference: nia (specified) expected 0x00000C00" \
    "corrupt exception vector names nia" -- \
    $RUNNER --dry-run --fault nia=0x00000700 tests/vectors/sample.json
# Memory.
expect_output "first difference: mem:0x00100200+1 (specified) expected 0x11 observed 0x99" \
    "corrupt stored word names the first byte" -- \
    $RUNNER --dry-run --fault mem:0x00100200=99 tests/vectors/sample.json
expect_output "first difference: mem:0x00100800+1 (unchanged)" \
    "stray memory write is caught" -- \
    $RUNNER --dry-run --no-randomize --fault mem:0x00100800=FF \
        tests/vectors/sample.json
# An `undefined` element must NOT be checked.
expect_status 0 "undefined outputs are not checked" -- \
    $RUNNER --dry-run --fault mq=0xDEADBEEF --fault gpr4=0x1 --fault cr0=0x9 \
        tests/vectors/undefined.json

echo "--- e2e: non-normative files never affect the exit status (D6)"
expect_status 0 "model-choice failure is informative only" -- \
    $RUNNER --dry-run --fault gpr5=0x1 tests/vectors/model-choice.json
expect_output "INFORMATIVE" "model-choice failure is labelled" -- \
    $RUNNER --dry-run --fault gpr5=0x1 tests/vectors/model-choice.json
expect_output "informative 1 (1 disagreed)" "informative failures are counted" -- \
    $RUNNER --dry-run --fault gpr5=0x1 tests/vectors/model-choice.json

echo "--- e2e: malformed vector files are rejected"
for f in tests/bad/*.json; do
    out=$($RUNNER --dry-run "$f" 2>&1)
    st=$?
    if [ "$st" -eq 3 ]; then
        ok
    else
        bad "$f should have been rejected (exit 3, got $st)" "$out"
    fi
done
expect_output "unknown key" "unknown key message" -- \
    $RUNNER --dry-run tests/bad/unknown_state_key.json
expect_output "duplicate object key" "duplicate key message" -- \
    $RUNNER --dry-run tests/bad/duplicate_key.json
expect_output "nesting depth" "deep nesting message" -- \
    $RUNNER --dry-run tests/bad/deep_nesting.json
expect_output "trailing data" "trailing data message" -- \
    $RUNNER --dry-run tests/bad/trailing_data.json
expect_output "fprf[3:0]" "fpcc message points at fprf" -- \
    $RUNNER --dry-run tests/bad/fpcc_field.json
expect_output "decision D2" "value+mask message cites D2" -- \
    $RUNNER --dry-run tests/bad/cr_value_mask.json
expect_output "major version 2" "unsupported major version names it" -- \
    $RUNNER --dry-run tests/bad/format_bad_major.json
expect_output "initial.nia is not permitted" "cia/nia asymmetry is enforced" -- \
    $RUNNER --dry-run tests/bad/initial_nia.json
expect_output "opcode bytes at cia" "initial.mem must not carry the opcode" -- \
    $RUNNER --dry-run tests/bad/mem_overlaps_opcode.json
# A newer MINOR is accepted, with unknown keys ignored (FORMAT.md §10).
sed 's/"format": "1.0"/"format": "1.9"/' tests/vectors/sample.json \
    > "$TMP/future.json"
expect_status 0 "a newer minor version is accepted" -- \
    $RUNNER --dry-run "$TMP/future.json"

echo "--- e2e: the sail wire protocol, against a mock harness"
if command -v python3 >/dev/null 2>&1; then
    MOCK=tests/mock_harness.py
    # The mock asserts the runner's side of the contract: all 149 elements
    # SET in order, nia == cia, and the opcode already in memory at cia (D1).
    PPC_MOCK_MODE=identity expect_output \
        "first difference: nia (specified) expected 0x00000C00 observed 0x00100000" \
        "identity step is caught at nia" -- \
        $RUNNER --backend sail --harness "$MOCK" tests/vectors/sample.json
    PPC_MOCK_MODE=advance expect_output \
        "first difference: gpr5 (specified) expected 0x0000000C" \
        "state round-trips through S lines" -- \
        $RUNNER --backend sail --harness "$MOCK" tests/vectors/sample.json
    PPC_MOCK_MODE=advance expect_status 0 \
        "a vector the mock satisfies passes over the wire" -- \
        $RUNNER --backend sail --harness "$MOCK" --replays 5 \
            tests/vectors/undefined.json
    PPC_MOCK_MODE=poke expect_output \
        "first difference: mem:0x00100800+1 (unchanged)" \
        "M lines round-trip and stray writes are caught" -- \
        $RUNNER --backend sail --harness "$MOCK" --mem-fill 0 \
            tests/vectors/undefined.json
else
    echo "  (skipped: python3 not available)"
fi

echo "--- e2e: determinism"
a=$($RUNNER --dry-run --seed 0x1234 --replays 3 --fault gpr9=0x1 \
        --json-report tests/vectors/sample.json 2>&1)
b=$($RUNNER --dry-run --seed 0x1234 --replays 3 --fault gpr9=0x1 \
        --json-report tests/vectors/sample.json 2>&1)
if [ "$a" = "$b" ]; then ok; else bad "same seed gave different reports"; fi
c=$($RUNNER --dry-run --seed 0x9999 --replays 3 --fault gpr9=0x1 \
        --json-report tests/vectors/sample.json 2>&1)
if [ "$a" != "$c" ]; then ok; else bad "different seeds gave the same report"; fi

echo "--- e2e: JSON report shape"
expect_output '"result":"summary"' "summary object present" -- \
    $RUNNER --dry-run --json-report tests/vectors/sample.json
expect_output '"element":"gpr5"' "failure object names the element" -- \
    $RUNNER --dry-run --json-report --fault gpr5=0x1 tests/vectors/sample.json
expect_output '"result":"fail"' "failure object is labelled" -- \
    $RUNNER --dry-run --json-report --fault gpr5=0x1 tests/vectors/sample.json
expect_output '"differences":' "failure object counts differences" -- \
    $RUNNER --dry-run --json-report --fault gpr5=0x1 tests/vectors/sample.json
expect_output '"model_commit":"676ef93417949b8220924866d803f5f2c3d6390a"' \
    "failure object records the model commit" -- \
    $RUNNER --dry-run --json-report --fault gpr5=0x1 tests/vectors/sample.json
expect_output '"result":"informative"' "informative verdicts are distinct" -- \
    $RUNNER --dry-run --json-report --fault gpr5=0x1 \
        tests/vectors/model-choice.json
expect_output '"result":"skip"' "skip verdicts are distinct" -- \
    $RUNNER --dry-run --json-report --skip-timing tests/vectors/timing.json
expect_output '"result":"unsupported"' "unsupported verdicts are distinct" -- \
    $RUNNER --backend custom --json-report tests/vectors/sample.json
expect_output '"result":"error"' "load errors appear in the JSON report" -- \
    $RUNNER --dry-run --json-report tests/bad/missing_cia.json
# Every JSON line must be a single well-formed object.
$RUNNER --dry-run --json-report --replays 2 --fault gpr5=0x1 \
    tests/vectors/sample.json > "$TMP/report.jsonl" 2>&1
if command -v python3 >/dev/null 2>&1; then
    if python3 -c '
import json, sys
n = 0
for line in open(sys.argv[1]):
    line = line.strip()
    if line:
        json.loads(line)
        n += 1
sys.exit(0 if n >= 2 else 1)
' "$TMP/report.jsonl"; then ok; else bad "JSON report lines are not valid JSON"; fi
else
    ok
fi

echo "--- e2e: usage and exit codes"
expect_status 2 "no arguments is a usage error" -- $RUNNER
expect_status 2 "unknown option is a usage error" -- $RUNNER --nope x
expect_status 2 "missing option value is a usage error" -- $RUNNER --seed
expect_status 2 "unknown backend is a usage error" -- \
    $RUNNER --backend nope tests/vectors
expect_status 2 "bad fault element is a usage error" -- \
    $RUNNER --dry-run --fault nosuch=0x1 tests/vectors
expect_status 0 "--help works" -- $RUNNER --help
expect_status 0 "--version works" -- $RUNNER --version
expect_status 3 "a missing path is an error" -- $RUNNER --dry-run /nonexistent
expect_status 1 "the custom backend template is unsupported, not a pass" -- \
    $RUNNER --backend custom tests/vectors/sample.json
expect_output "src/step_custom.c" "custom backend says what to edit" -- \
    $RUNNER --backend custom tests/vectors/sample.json
expect_status 3 "missing sail harness fails cleanly" -- \
    $RUNNER --backend sail --harness /nonexistent/harness \
        tests/vectors/sample.json
expect_output "harness not found" "missing harness message is clear" -- \
    $RUNNER --backend sail --harness /nonexistent/harness \
        tests/vectors/sample.json

rm -rf "$TMP"
printf '  %d checks, %d failed\n' "$((pass + fail))" "$fail"
[ "$fail" -eq 0 ]
