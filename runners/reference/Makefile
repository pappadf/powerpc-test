# runners/reference — the portable C reference runner.
#
# Dependencies: a C99 compiler, libc, and zlib.  Nothing else, by design
# (the reference-runner contract in runners/reference/README.md): emulator authors must be able to build this inside their own
# tree without acquiring a package manager first.
#
#   make            build ./ppc-runner
#   make test       build and run the whole test suite
#   make clean      remove build products
#
# Overridable: CC, CFLAGS, LDFLAGS, ZLIB_CFLAGS, ZLIB_LIBS.

CC      ?= cc
CFLAGS  ?= -std=c99 -Wall -Wextra -Wpedantic -O2
LDFLAGS ?=

ZLIB_CFLAGS ?=
ZLIB_LIBS   ?= -lz

BUILD := build
BIN   := ppc-runner

CORE_SRCS := \
	src/util.c \
	src/json.c \
	src/mem.c \
	src/state.c \
	src/rng.c \
	src/vector.c \
	src/envelope.c \
	src/compare.c \
	src/step_dryrun.c \
	src/step_sail.c \
	src/step_custom.c

MAIN_SRCS := src/main.c

CORE_OBJS := $(patsubst src/%.c,$(BUILD)/%.o,$(CORE_SRCS))
MAIN_OBJS := $(patsubst src/%.c,$(BUILD)/%.o,$(MAIN_SRCS))

TEST_SRCS := \
	tests/test_json.c \
	tests/test_state.c \
	tests/test_vector.c \
	tests/test_compare.c \
	tests/test_random.c

TEST_BINS := $(patsubst tests/%.c,$(BUILD)/%,$(TEST_SRCS))

.PHONY: all test unit e2e clean

all: $(BIN)

$(BIN): $(CORE_OBJS) $(MAIN_OBJS)
	$(CC) $(CFLAGS) $(LDFLAGS) -o $@ $^ $(ZLIB_LIBS)

$(BUILD)/%.o: src/%.c | $(BUILD)
	$(CC) $(CFLAGS) $(ZLIB_CFLAGS) -c -o $@ $<

$(BUILD)/%: tests/%.c $(CORE_OBJS) | $(BUILD)
	$(CC) $(CFLAGS) $(ZLIB_CFLAGS) $(LDFLAGS) -o $@ $< $(CORE_OBJS) $(ZLIB_LIBS)

$(BUILD):
	mkdir -p $(BUILD)

test: unit e2e

unit: $(TEST_BINS)
	@rc=0; for t in $(TEST_BINS); do \
		echo "--- $$t"; \
		$$t || rc=1; \
	done; exit $$rc

e2e: $(BIN)
	@sh tests/run_e2e.sh

clean:
	rm -rf $(BUILD) $(BIN) tests/tmp
