# powerpc-test top-level Makefile
#
# The powerpc-sail submodule is the oracle: `make emulator` builds it in place.
# Everything else in this repo talks to the built emulator through its CLI
# contract (the wire protocol in docs/DECISIONS.md §4, and generator/HARNESS.md
# for the protocol as built) and never patches the model.
#
# Ground rule for every target below: **a target must never succeed silently
# after doing nothing.** A target with nothing to do says exactly what is
# missing and exits non-zero, rather than letting empty work report green.
#
#   make help        list the targets and what each one needs

SUBMODULE   := powerpc-sail

# Which processor the oracle models.  The submodule builds one core at a time
# and names every artefact after it, so this variable selects the emulator and
# harness this repository talks to.  The five it offers are the five 32-bit
# PowerPC parts it models; `make CORE=p750 test` replays against the G3.
#
# The default is the 601 because that is what the vectors in vectors/smoke/
# were generated against — a vector is only meaningful against the core it was
# produced from, which is why provenance records it (spec/FORMAT.md).
CORE        ?= p601
CORES       := p601 p603 p604 p604e p750
ifeq ($(filter $(CORE),$(CORES)),)
$(error CORE=$(CORE) is not one of: $(CORES))
endif

EMULATOR    := $(SUBMODULE)/build/ppc_$(CORE)
SMOKE_DIR   := vectors/smoke
RUNNER_DIR  := runners/reference

# The single-step harness binary name is fixed by docs/DECISIONS.md §4.
HARNESS     := $(SUBMODULE)/build/ppc_$(CORE)_harness

# Contracts with components other milestones own. Override on the command line
# if a name changes; keep these in sync with CONTRIBUTING.md ("Build contracts").
RUNNER_BIN  ?= $(RUNNER_DIR)/ppc-runner
GENERATOR   ?= generator/generate.py

# What `make generate` runs once the generator exists. TIER/OUT are what CI's
# model-bump job varies (it regenerates into a scratch tree and diffs).
TIER        ?= smoke
OUT         ?= $(SMOKE_DIR)
# Vectors per instruction. The generator's own default is higher; a tier of
# 206 instructions is long enough that CI (the model-bump review) wants a
# smaller number than a release run does.
COUNT       ?= 6
GENERATE_CMD ?= $(PYTHON) $(GENERATOR) --tier $(TIER) --out $(OUT) --seed $(SEED) \
                --count $(COUNT)

PYTHON      ?= python3
SCRIPTS     := .github/scripts

# Replay knobs (spec/RUNNING.md: a runner SHOULD randomize unlisted state and
# MUST log its seed). SEED=0 means "fixed, reproducible"; `make selfcheck`
# picks a fresh random one and prints it.
SEED        ?= 0
REPLAYS     ?= 4
# `make selfcheck` uses a heavier replay count than `make test`.
SELFCHECK_REPLAYS ?= 16
RUNNER_FLAGS ?= --harness $(HARNESS) --seed $(SEED) --replays $(REPLAYS)

.PHONY: all help emulator harness runner generate test dryrun selfcheck \
        minimize release check-pin check-provenance lint validate-schema \
        compile-python check-size smoke-nonempty clean

all: emulator

help:
	@echo "powerpc-test targets   (CORE=$(CORE); one of: $(CORES))"
	@echo "  emulator          build the submodule model emulator (needs sail + gcc)"
	@echo "  harness           build the single-step harness in the submodule (needs M0)"
	@echo "  runner            build the reference runner (needs M1.8)"
	@echo "  test              round-trip: replay $(SMOKE_DIR) through runner+harness"
	@echo "  dryrun            model-free: vectors + runner only, no harness needed"
	@echo "  selfcheck         test again with a fresh random seed and more replays"
	@echo "  lint              schema validation + python byte-compile + size gate"
	@echo "  validate-schema   check spec/vector.schema.json and any vector files"
	@echo "  check-size        no oversized or release-only files in git (the repository layout in README.md)"
	@echo "  check-pin         submodule clean and matching the recorded pointer"
	@echo "  check-provenance  vector provenance model.commit == submodule pointer"
	@echo "  generate/minimize/release   generator pipeline (M3, not yet implemented)"

# --- Oracle -----------------------------------------------------------------

emulator:
	@git submodule update --init $(SUBMODULE)
	$(MAKE) -C $(SUBMODULE) emulator CORE=$(CORE)

# The single-step harness (docs/DECISIONS.md §4) is upstream work — milestone
# M0. It is built in the submodule, never patched from here (the no-Sail-code-here rule in CONTRIBUTING.md).
harness:
	@git submodule update --init $(SUBMODULE)
	@grep -qE '(^|[[:space:]])harness:' $(SUBMODULE)/Makefile || { \
		echo "ERROR: the pinned $(SUBMODULE) has no 'harness' target."; \
		echo "  The single-step harness is upstream milestone M0 (the harness contract in generator/HARNESS.md,"; \
		echo "  protocol in docs/DECISIONS.md §4). It must be implemented in"; \
		echo "  powerpc-sail, merged to main, and the submodule pointer bumped"; \
		echo "  here. Nothing that replays vectors can work until then."; \
		exit 1; }
	$(MAKE) -C $(SUBMODULE) harness CORE=$(CORE)
	@test -x $(HARNESS) || { \
		echo "ERROR: $(SUBMODULE) built but $(HARNESS) is missing."; \
		echo "  docs/DECISIONS.md §4 fixes this path; update it there and here"; \
		echo "  together if it must change."; exit 1; }

# Fail if the submodule is dirty or ahead of the recorded pointer (§4.6, §10.4).
check-pin:
	@test -z "$$(git -C $(SUBMODULE) status --porcelain)" || \
		{ echo "ERROR: submodule $(SUBMODULE) has uncommitted changes"; exit 1; }
	@test "$$(git -C $(SUBMODULE) rev-parse HEAD)" = \
	      "$$(git ls-tree HEAD $(SUBMODULE) | awk '{print $$3}')" || \
		{ echo "ERROR: submodule $(SUBMODULE) checkout differs from recorded pointer"; exit 1; }
	@echo "submodule pin OK: $$(git -C $(SUBMODULE) rev-parse HEAD)"

# The other half of CI item 4 (CI item 4, §7.5): released files must name the
# model commit this repository pins. Vacuous until vectors exist, and says so.
check-provenance:
	@$(PYTHON) $(SCRIPTS)/check-provenance.py

# --- Runner -----------------------------------------------------------------

runner:
	$(MAKE) -C $(RUNNER_DIR)
	@test -x $(RUNNER_BIN) || { \
		echo "ERROR: $(RUNNER_DIR) built but $(RUNNER_BIN) is missing."; \
		echo "  Set RUNNER_BIN=<path> (top-level Makefile) to the runner's"; \
		echo "  actual binary name."; exit 1; }

# --- Generation (implemented in M3; see TODO.md) ----------------------------

# With no --instruction the generator does the whole tier, which is what a
# release run and the CI model-bump diff both need. Override COUNT for a
# faster pass, or call the generator directly with -i for one instruction.
generate:
	@test -f $(GENERATOR) || { \
		echo "ERROR: generator entry point $(GENERATOR) is missing"; \
		echo "  override with GENERATOR=<path>"; \
		exit 1; }
	$(GENERATE_CMD)

# Re-run greedy set-cover over stored bitmaps. Needs no harness and no model:
# that is the point of storing each kept vector's bitmap alongside the suite
# (the coverage-closure design in generator/coverage/README.md step 4) -- a suite can be re-minimized when the model changes
# without regenerating anything.
BITMAPS ?= generator/coverage/bitmaps/smoke.json
minimize:
	@test -f $(BITMAPS) || { \
		echo "ERROR: no stored bitmaps at $(BITMAPS)"; \
		echo "  produce them first:  $(PYTHON) generator/coverage/close.py --bitmaps $(BITMAPS) ..."; \
		echo "  or point BITMAPS=<file> at an existing set."; \
		exit 1; }
	$(PYTHON) generator/coverage/close.py --reminimize $(BITMAPS)

release:
	@echo "TODO(M3): provenance-stamped release packaging not yet implemented" && exit 1

# --- Test: replay smoke tier through the reference runner (M2, CI item 1) ---

# Refuse to "pass" on an empty tier: replaying zero vectors is not a 100% pass
# rate, it is no test at all (CI item 1).
smoke-nonempty:
	@n=$$(find $(SMOKE_DIR) -type f \( -name '*.json' -o -name '*.json.gz' \) 2>/dev/null | wc -l); \
	 if [ "$$n" -eq 0 ]; then \
		echo "ERROR: $(SMOKE_DIR) contains no vector files."; \
		echo "  The round-trip check requires a populated smoke tier (M1.7)."; \
		echo "  Reporting success on zero vectors would be a lie, so this fails."; \
		exit 1; \
	 fi; \
	 echo "smoke tier: $$n vector file(s)"

# File rules, not the phony targets, so an already-built binary (CI downloads
# one as an artifact rather than rebuilding the model in every job) is used
# as-is, while a stale one is rebuilt when its sources move.
MODEL_SRCS  := $(wildcard $(SUBMODULE)/model/*.sail $(SUBMODULE)/model/cores/*/*.sail)
RUNNER_SRCS := $(wildcard $(RUNNER_DIR)/*.c $(RUNNER_DIR)/*.h \
                          $(RUNNER_DIR)/src/*.c $(RUNNER_DIR)/src/*.h)

$(HARNESS): $(MODEL_SRCS)
	@$(MAKE) harness

$(RUNNER_BIN): $(RUNNER_SRCS)
	@$(MAKE) runner

test: check-pin smoke-nonempty $(HARNESS) $(RUNNER_BIN)
	$(RUNNER_BIN) $(RUNNER_FLAGS) $(SMOKE_DIR)

# A model-free check that works *today*, before the M0 harness exists: the
# runner's dry-run backend applies each vector's own `final` state, so this
# exercises the loader, the randomization envelope and the whole comparison
# engine against the real smoke tier.
#
# It is NOT the round-trip check and must never be described as one: with the
# vector as its own oracle it cannot catch model drift, harness drift or a
# wrong expected output. It catches malformed vectors and runner regressions.
#
# The negative control is the point of the second half: a comparison engine
# that reports nothing would make the first half pass vacuously, so an
# injected fault must be caught, or this target fails.
dryrun: smoke-nonempty $(RUNNER_BIN)
	$(RUNNER_BIN) --backend dry-run --seed $(SEED) --replays $(REPLAYS) $(SMOKE_DIR)
	@echo "negative control: an injected fault MUST be reported"
	@if $(RUNNER_BIN) --backend dry-run --seed $(SEED) --replays 1 \
	      --fault gpr0=0x00000001 $(SMOKE_DIR) >/dev/null 2>&1; then \
		echo "ERROR: the injected fault was NOT detected — the comparison"; \
		echo "  engine is passing vacuously, so a green dry-run means nothing."; \
		exit 1; \
	 else \
		echo "OK: injected fault detected (runner exited non-zero, as required)"; \
	 fi

# CI item 2 (CI item 2): the same replay with a *fresh* random seed and more
# replays per vector, so unlisted-state dependencies the generator missed show
# up. The seed is printed first thing — a failure here is only useful if it can
# be reproduced with `make test SEED=<that seed> REPLAYS=<that count>`.
selfcheck: SEED := $(shell od -An -N4 -tu4 /dev/urandom | tr -d ' ')
selfcheck: REPLAYS := $(SELFCHECK_REPLAYS)
selfcheck: check-pin smoke-nonempty $(HARNESS) $(RUNNER_BIN)
	@echo "self-fuzz spot-check: SEED=$(SEED) REPLAYS=$(REPLAYS)"
	@echo "reproduce with: make test SEED=$(SEED) REPLAYS=$(REPLAYS)"
	$(RUNNER_BIN) $(RUNNER_FLAGS) $(SMOKE_DIR)

# --- Lint: fast checks, no Sail toolchain, no built emulator ----------------

lint: validate-schema compile-python check-size

# Two complementary checks: this repo's schema-level check (is the schema
# itself a valid JSON Schema, and do the vector files satisfy it?) and the
# spec's own structural validator (the FORMAT.md rules JSON Schema cannot
# express). The latter's --selftest proves it still rejects the deliberately
# bad examples, so a validator that has stopped validating is caught too.
validate-schema:
	@$(PYTHON) $(SCRIPTS)/validate-schema.py
	@if [ -f spec/validate.py ]; then \
		echo "running spec/validate.py --selftest (good and deliberately-bad examples)"; \
		$(PYTHON) spec/validate.py --selftest || exit 1; \
		n=$$(find vectors -type f \( -name '*.json' -o -name '*.json.gz' \) 2>/dev/null | wc -l); \
		if [ "$$n" -gt 0 ]; then \
			echo "running spec/validate.py over $$n vector file(s)"; \
			$(PYTHON) spec/validate.py vectors || exit 1; \
		else \
			echo "NOTE: no vector files to validate yet (M1.7)"; \
		fi; \
	 else \
		echo "NOTE: spec/validate.py not present yet (M1.5) — not run"; \
	 fi

# Byte-compile every Python source in the repo. Reports the file count so an
# empty tree cannot masquerade as a clean one. PYTHONPYCACHEPREFIX keeps the
# generated .pyc files out of the working tree entirely.
compile-python:
	@files=$$(find generator spec $(SCRIPTS) -name '*.py' 2>/dev/null | wc -l); \
	 echo "byte-compiling $$files python file(s)"; \
	 if [ "$$files" -eq 0 ]; then \
		echo "NOTE: no python sources found (generator is M3) — nothing compiled"; \
	 else \
		PYTHONPYCACHEPREFIX=$${TMPDIR:-/tmp}/powerpc-test-pycache \
		$(PYTHON) -m compileall -q generator spec $(SCRIPTS) || exit 1; \
	 fi

check-size:
	@$(PYTHON) $(SCRIPTS)/check-large-files.py


clean:
	-$(MAKE) -C $(SUBMODULE) clean
	-$(MAKE) -C $(RUNNER_DIR) clean
	-find . -name '__pycache__' -type d -prune -exec rm -rf {} +
