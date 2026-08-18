#!/usr/bin/env bash
# Build the markdown review report for a submodule (model) bump.
#
# CI item 3 (CI item 3): "a semantic model change must be *visible* as
# changed expected outputs and reviewed like a snapshot test."  Two halves:
#
#   * what moved upstream — commits, diffstat, and whether any *model* source
#     was touched.  Needs nothing but git, so it works today.
#   * what that did to the vectors — the regenerated-tier diff.  Needs the
#     generator (M3) and the single-step harness (M0).  When those are
#     missing, this report says so loudly instead of implying the bump was
#     reviewed.
#
# Usage:
#   model-bump-report.sh <old-sha> <new-sha> [vector-diff-file] > report.md
#
# Exit status is 0 whenever a report could be produced; the workflow decides
# what is blocking.

set -euo pipefail

SUBMODULE=powerpc-sail
MAX_DIFF_LINES=400

old=${1:?usage: model-bump-report.sh <old-sha> <new-sha> [vector-diff-file]}
new=${2:?usage: model-bump-report.sh <old-sha> <new-sha> [vector-diff-file]}
vector_diff=${3:-}

short() { git -C "$SUBMODULE" rev-parse --short "$1" 2>/dev/null || echo "$1"; }

have_commit() {
  git -C "$SUBMODULE" cat-file -e "$1^{commit}" 2>/dev/null
}

echo "## Model bump review (CI item 3)"
echo
echo "The pinned \`$SUBMODULE\` commit moved:"
echo
echo '```'
echo "old  $old"
echo "new  $new"
echo '```'
echo

if ! have_commit "$old" || ! have_commit "$new"; then
  echo "> **Cannot describe the change**: one of these commits is not present"
  echo "> in the submodule clone (fetch failed, or the commit is not on"
  echo "> \`main\`). A pointer that is unreachable from \`main\` is itself a"
  echo "> pin-hygiene failure — see the \`pin-hygiene\` job."
  exit 0
fi

echo "### Upstream commits"
echo
echo '```'
git -C "$SUBMODULE" log --oneline --no-decorate "$old..$new" | head -100
echo '```'
echo

echo "### Files changed upstream"
echo
echo '```'
git -C "$SUBMODULE" diff --stat=140,120 --stat-count=40 "$old" "$new"
echo '```'
echo

# Classify: did anything that can change *behaviour* move?  `model/` holds the
# Sail sources; the C driver under `src/` (or wherever the runtime driver
# lives) can change harness behaviour too.  Everything else — tests, docs,
# README — cannot change what the oracle answers.
changed=$(git -C "$SUBMODULE" diff --name-only "$old" "$new")
model_changed=$(printf '%s\n' "$changed" | grep -E '^model/.*\.sail$' || true)
build_changed=$(printf '%s\n' "$changed" | grep -E '^(Makefile|src/|c/|.*\.c$|.*\.h$)' || true)

echo "### Semantic risk"
echo
if [ -n "$model_changed" ]; then
  echo "**Model sources changed** — expect vector outputs to move. Review the"
  echo "regenerated-tier diff below the way you would review a snapshot test:"
  echo "every changed expected output must be explainable by one of these"
  echo "commits, and must be a change you believe is a *fix*."
  echo
  echo '```'
  printf '%s\n' "$model_changed" | head -40
  echo '```'
elif [ -n "$build_changed" ]; then
  echo "No \`model/*.sail\` change, but build/driver files moved — the oracle"
  echo "binary can still behave differently. Treat the vector diff as load-bearing."
else
  echo "No \`model/*.sail\` and no build/driver files changed. A vector diff"
  echo "here would be surprising and should be investigated, not accepted."
fi
echo

echo "### Regenerated smoke tier vs. the committed tier"
echo
if [ -z "$vector_diff" ]; then
  echo "> ⚠️ **The smoke tier was NOT regenerated for this bump.**"
  echo ">"
  echo "> The generator (M3) and/or the single-step harness (M0) do not exist"
  echo "> yet, so CI cannot show what this model change does to the expected"
  echo "> outputs. **This bump has not been reviewed for vector impact.**"
  echo ">"
  echo "> This is expected before M3.9 lands and is not a reason to block the"
  echo "> bump — but it *is* a reason to re-check the vectors by hand once the"
  echo "> generator exists (see /TODO.md M3.9)."
elif [ ! -s "$vector_diff" ]; then
  echo "No difference: regenerating the smoke tier at the new model commit"
  echo "reproduces the committed tier byte-for-byte."
  echo
  echo "If model sources changed, that means the change was not observable in"
  echo "the smoke tier — either genuinely (refactor, docs, an untested path) or"
  echo "because coverage is missing. Say which in the PR description."
else
  lines=$(wc -l < "$vector_diff")
  echo "\`$lines\` diff line(s). Full diff is attached as the"
  echo "\`model-bump-report\` workflow artifact."
  echo
  echo '```diff'
  head -n "$MAX_DIFF_LINES" "$vector_diff"
  if [ "$lines" -gt "$MAX_DIFF_LINES" ]; then
    echo "... truncated, $((lines - MAX_DIFF_LINES)) more line(s); see the artifact"
  fi
  echo '```'
  echo
  echo "**Review every changed expected output.** A vector is a claim about the"
  echo "model's behaviour; changing one silently changes what the suite asserts."
  echo "If a change looks wrong, it may be an upstream model bug — that is a"
  echo "win, and it belongs in a powerpc-sail issue before this bump merges."
fi
echo
echo "---"
echo
echo "_Vectors are versioned, correctable artifacts (the honest-framing rule in README.md). If this bump"
echo "changes released expectations, it needs a CHANGELOG entry._"
