/* vector.h — the in-memory model of a vector file, and its loader.
 *
 * A vector file is `{ "format": "1.0", "provenance": {...},
 * "vectors": [ ... ] }`, gzipped or plain (spec/FORMAT.md §1,
 * spec/vector.schema.json).
 *
 * The loader is strict about everything the format declares closed: unknown
 * keys, malformed hex, out-of-range register numbers, unknown flat element
 * names, addresses outside the test window and contradictions between
 * `exception` and `final` are all errors — this runner is the executable
 * definition of the format, and silently ignoring a typo in a vector would
 * turn a broken vector into a passing one.  The two deliberate exceptions are
 * `flags`, which FORMAT.md §4.9 designates the extension point, and any file
 * whose `format` MINOR is newer than this runner's (§10).
 */
#ifndef PPCTEST_VECTOR_H
#define PPCTEST_VECTOR_H

#include <stddef.h>
#include <stdint.h>

#include "state.h"

/* A run of bytes at a physical address (a `mem` entry, or a `mem:0xA+N`
 * element name).  `bytes` is NULL for ranges that only name a region
 * (the `undefined` list). */
typedef struct {
    uint32_t       addr;
    size_t         len;
    unsigned char *bytes;
} ppc_mem_range;

typedef struct {
    ppc_mem_range *r;
    size_t         n;
    size_t         cap;
} ppc_ranges;

typedef enum {
    PPC_ACC_READ = 0,
    PPC_ACC_WRITE,
    PPC_ACC_FETCH,
    PPC_ACC_UNSPEC
} ppc_acc_kind;

typedef struct {
    uint32_t     addr;
    uint32_t     width; /* bytes */
    ppc_acc_kind kind;
} ppc_access;

typedef struct {
    char    *name;      /* vector name, may be NULL */
    char    *asm_text;  /* disassembly, may be NULL */
    uint32_t opcode;

    /* initial: which elements the vector pins, and to what. */
    unsigned char init_present[PPC_NELEM];
    uint64_t      init_value[PPC_NELEM];
    ppc_ranges    init_mem;

    /* final: category (a), "specified — must match". */
    unsigned char fin_present[PPC_NELEM];
    uint64_t      fin_value[PPC_NELEM];
    ppc_ranges    fin_mem;

    /* `undefined`: category (c), "written, value unchecked". */
    unsigned char undef[PPC_NELEM];
    ppc_ranges    undef_mem;

    /* Informational; carried for --verbose and for future cross-checks. */
    char       **reads;
    size_t       nreads;
    char       **writes;
    size_t       nwrites;
    ppc_access  *acc;
    size_t       nacc;

    int has_exception; /* `exception` present and non-null */
    int timing;        /* flags.timing */
} ppc_vector;

typedef struct {
    uint32_t base;
    uint32_t size;
} ppc_window;

/* The randomization envelope is defined per vector family, not globally
 * (RUNNING.md §3).  The family follows the tier. */
typedef enum {
    PPC_FAMILY_CORE = 0, /* smoke, full, soak */
    PPC_FAMILY_MMU  = 1  /* mmu */
} ppc_family;

typedef struct {
    ppc_window window;      /* mem_window, or the DECISIONS.md §5 default */
    int        have_window;
    int        normative;   /* 0 only when provenance says "normative": false */
    ppc_family family;
    char      *tier;
    char      *instruction;
    char      *model_commit;
    char      *generator_version;
    char      *seed;
    ppc_core       core;   /* provenance.model.core; PPC_CORE_DEFAULT if the
                            * key is absent, which means p601 (FORMAT.md §8) */
} ppc_provenance;

typedef struct {
    char          *path;
    char          *stem;    /* basename with .json/.json.gz stripped */
    int            fmt_major;
    int            fmt_minor;
    ppc_provenance prov;
    ppc_vector    *v;
    size_t         nv;
} ppc_vecfile;

/* The format version this runner implements (FORMAT.md §10).  A file with a
 * higher MAJOR is refused; a file with a higher MINOR is accepted and its
 * unrecognized keys are ignored. */
#define PPC_FORMAT_MAJOR 1
#define PPC_FORMAT_MINOR 0

#define PPC_DEFAULT_WINDOW_BASE 0x00100000u
#define PPC_DEFAULT_WINDOW_SIZE 0x00010000u

/* Load and fully validate a vector file.  Returns NULL with a message in
 * `err` on any problem.  The caller owns the result. */
ppc_vecfile *ppc_vecfile_load(const char *path, char *err, size_t errlen);

/* As above, but with `strict` also applying the *emitter* rules of FORMAT.md
 * §2 — upper-case hex digits, no `_` separators, zero-padded to the element's
 * exact width.  A reader is required to tolerate all three (§2: "readers MUST
 * be more tolerant than writers"), so the runner is tolerant by default and
 * offers --strict for checking a generator's output. */
ppc_vecfile *ppc_vecfile_load_ex(const char *path, int strict, char *err,
                                 size_t errlen);

/* Parse an already-in-memory document; exposed for the unit tests. */
ppc_vecfile *ppc_vecfile_parse(const char *text, size_t len, const char *path,
                               char *err, size_t errlen);
ppc_vecfile *ppc_vecfile_parse_ex(const char *text, size_t len,
                                  const char *path, int strict,
                                  char *err, size_t errlen);

void ppc_vecfile_free(ppc_vecfile *f);

/* True if `addr` falls inside any range of `rs`; if `which` is non-NULL it
 * receives the index of the containing range. */
int ppc_ranges_contain(const ppc_ranges *rs, uint32_t addr, size_t *which);

#endif /* PPCTEST_VECTOR_H */
