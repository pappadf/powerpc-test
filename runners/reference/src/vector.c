#include "vector.h"
#include "json.h"
#include "util.h"

#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include <zlib.h>

/* Sanity limits.  Vector files are untrusted input. */
#define MAX_FILE_BYTES   ((size_t)1 << 30) /* 1 GiB decompressed          */
#define MAX_MEM_ENTRY    ((size_t)1 << 20) /* 1 MiB per `mem` entry       */
#define MAX_MEM_RANGE_LEN 0x10000u         /* 64 KiB per `mem:0xA+N` name */

/* ---------------------------------------------------------------- errors */

typedef struct {
    char       *err;
    size_t      errlen;
    const char *path;
    long        vindex; /* -1 while parsing file-level structure */
    const char *vname;
    /* Set once the file's `format` has been read.  A file from a newer MINOR
     * of the same MAJOR may carry keys this runner does not know, and
     * FORMAT.md §10 requires those to be ignored rather than rejected. */
    int         lenient;
    /* The window this file declares, for the confinement checks of §7.2. */
    ppc_window  window;
    /* Also apply the *emitter* rules of FORMAT.md §2 — upper-case digits, no
     * underscores, zero-padded to the element's exact width.  Readers are
     * required to be more tolerant than writers, so this is off by default
     * and offered as --strict for checking a generator's output. */
    int         strict;
} vctx;

static int verr(vctx *c, const char *fmt, ...)
{
    char    msg[512];
    va_list ap;

    va_start(ap, fmt);
    vsnprintf(msg, sizeof(msg), fmt, ap);
    va_end(ap);

    if (c->err != NULL && c->errlen > 0) {
        if (c->vindex >= 0) {
            snprintf(c->err, c->errlen, "%s: vector %ld (%s): %s",
                     c->path ? c->path : "<input>", c->vindex,
                     c->vname ? c->vname : "unnamed", msg);
        } else {
            snprintf(c->err, c->errlen, "%s: %s",
                     c->path ? c->path : "<input>", msg);
        }
    }
    return -1;
}

/* Reject an unknown key, unless the file is from a newer minor version, in
 * which case FORMAT.md §10 requires readers to ignore it. */
static int unknown_key(vctx *c, const char *where, const char *key)
{
    if (c->lenient) {
        return 0;
    }
    return verr(c, "%s: unknown key \"%s\"", where, key);
}

/* Does [addr, addr+len) lie entirely inside the file's declared test memory
 * window (FORMAT.md §7.2)? */
static int in_window(const vctx *c, uint32_t addr, uint64_t len)
{
    if (addr < c->window.base) {
        return 0;
    }
    return ((uint64_t)addr - c->window.base) + len <= (uint64_t)c->window.size;
}

/* ---------------------------------------------------------------- ranges */

static void ranges_add(ppc_ranges *rs, uint32_t addr, size_t len,
                       unsigned char *bytes)
{
    if (rs->n == rs->cap) {
        rs->cap = rs->cap ? rs->cap * 2 : 4;
        rs->r = xrealloc(rs->r, rs->cap * sizeof(*rs->r));
    }
    rs->r[rs->n].addr = addr;
    rs->r[rs->n].len = len;
    rs->r[rs->n].bytes = bytes;
    rs->n++;
}

static void ranges_free(ppc_ranges *rs)
{
    size_t i;
    for (i = 0; i < rs->n; i++) {
        free(rs->r[i].bytes);
    }
    free(rs->r);
    rs->r = NULL;
    rs->n = 0;
    rs->cap = 0;
}

int ppc_ranges_contain(const ppc_ranges *rs, uint32_t addr, size_t *which)
{
    size_t i;
    for (i = 0; i < rs->n; i++) {
        /* Ranges may wrap the 32-bit address space; compare by offset. */
        uint32_t off = addr - rs->r[i].addr;
        if ((uint64_t)off < (uint64_t)rs->r[i].len) {
            if (which != NULL) {
                *which = i;
            }
            return 1;
        }
    }
    return 0;
}

/* -------------------------------------------------------------- scalars */

static int want_hex(vctx *c, const json_value *v, const char *what,
                    unsigned bits, uint64_t *out)
{
    const char *s = json_string(v);
    if (s == NULL) {
        return verr(c, "%s: expected a hex string, got %s", what,
                    v ? json_type_name(v->type) : "nothing");
    }
    if (hex_parse_uint(s, bits, out) != 0) {
        return verr(c, "%s: malformed or over-wide %u-bit hex value \"%s\"",
                    what, bits, s);
    }
    if (c->strict) {
        size_t want = hex_digits_for_bits(bits);
        size_t i;
        if (strlen(s) != want + 2) {
            return verr(c, "%s: \"%s\" is not zero-padded to %lu hex digits "
                           "(FORMAT.md §2)", what, s, (unsigned long)want);
        }
        for (i = 2; s[i] != '\0'; i++) {
            if (s[i] >= 'a' && s[i] <= 'f') {
                return verr(c, "%s: \"%s\" uses lower-case hex digits "
                               "(FORMAT.md §2)", what, s);
            }
        }
    }
    return 0;
}

/* Strict decimal index, no leading zeros, within [0, count). */
static int parse_index(const char *s, int count, int *out)
{
    long v;
    char *end;
    if (s == NULL || s[0] == '\0') {
        return -1;
    }
    if (s[0] == '0' && s[1] != '\0') {
        return -1;
    }
    if (s[0] < '0' || s[0] > '9') {
        return -1;
    }
    v = strtol(s, &end, 10);
    if (*end != '\0' || v < 0 || v >= (long)count) {
        return -1;
    }
    *out = (int)v;
    return 0;
}

static void set_elem(unsigned char *present, uint64_t *value, int id,
                     uint64_t v)
{
    present[id] = 1;
    value[id] = v & ppc_elem_mask(ppc_elems[id].bits);
}

/* An object keyed by register number: gpr, fpr, cr, sprg, sr, batu, batl. */
static int parse_indexed(vctx *c, const json_value *o, const char *key,
                         int base_id, int count,
                         unsigned char *present, uint64_t *value)
{
    size_t i;
    if (!json_is(o, JSON_OBJECT)) {
        return verr(c, "%s: expected an object keyed by register number", key);
    }
    for (i = 0; i < json_obj_len(o); i++) {
        const char *k = json_obj_key(o, i);
        int         idx;
        uint64_t    v;
        char        what[64];

        if (parse_index(k, count, &idx) != 0) {
            return verr(c, "%s: bad register index \"%s\" (expected 0..%d, "
                           "decimal, no leading zeros)", key, k, count - 1);
        }
        snprintf(what, sizeof(what), "%s[%s]", key, k);
        if (want_hex(c, json_obj_val(o, i), what,
                     ppc_elems[base_id + idx].bits, &v) != 0) {
            return -1;
        }
        set_elem(present, value, base_id + idx, v);
    }
    return 0;
}

/* Distribute a whole packed register word across its named fields.  Accepted
 * as a reader convenience for hand-written vectors: a packed value specifies
 * every field of the register.  Generated files use the named-field form
 * (decision D2). */
static void unpack_into(int first, int last, uint32_t word,
                        unsigned char *present, uint64_t *value)
{
    int id;
    for (id = first; id <= last; id++) {
        set_elem(present, value, id,
                 (uint64_t)(word >> ppc_elems[id].pos));
    }
}

/* An object keyed by field name: xer, fpscr.  `prefix` is "xer." or "fpscr.". */
static int parse_fields(vctx *c, const json_value *o, const char *key,
                        const char *prefix, int first, int last,
                        unsigned char *present, uint64_t *value)
{
    size_t i;

    if (json_is(o, JSON_STRING)) {
        uint64_t w;
        if (want_hex(c, o, key, 32, &w) != 0) {
            return -1;
        }
        unpack_into(first, last, (uint32_t)w, present, value);
        return 0;
    }
    if (!json_is(o, JSON_OBJECT)) {
        return verr(c, "%s: expected an object of named fields (or a packed "
                       "32-bit hex string)", key);
    }
    if (json_obj_get(o, "value") != NULL || json_obj_get(o, "mask") != NULL) {
        return verr(c, "%s: the value+mask form was rejected by decision D2; "
                       "use named fields (DECISIONS.md §3.3/§3.4)", key);
    }
    for (i = 0; i < json_obj_len(o); i++) {
        const char *k = json_obj_key(o, i);
        char        flat[64];
        int         id;
        uint64_t    v;

        snprintf(flat, sizeof(flat), "%s%s", prefix, k);
        id = ppc_elem_by_name(flat);
        if (id < 0 || id < first || id > last) {
            if (strcmp(flat, "fpscr.fpcc") == 0) {
                return verr(c, "fpscr.fpcc is not a separate element: it is "
                               "fprf[3:0] (DECISIONS.md §3.3)");
            }
            return verr(c, "%s: unknown field \"%s\"", key, k);
        }
        if (want_hex(c, json_obj_val(o, i), flat, ppc_elems[id].bits,
                     &v) != 0) {
            return -1;
        }
        set_elem(present, value, id, v);
    }
    return 0;
}

static int parse_cr(vctx *c, const json_value *o, unsigned char *present,
                    uint64_t *value)
{
    if (json_is(o, JSON_STRING)) {
        uint64_t w;
        if (want_hex(c, o, "cr", 32, &w) != 0) {
            return -1;
        }
        unpack_into(PPC_E_CR0, PPC_E_CR0 + 7, (uint32_t)w, present, value);
        return 0;
    }
    if (json_is(o, JSON_OBJECT) &&
        (json_obj_get(o, "value") != NULL || json_obj_get(o, "mask") != NULL)) {
        return verr(c, "cr: the value+mask form was rejected by decision D2; "
                       "use per-field keys \"0\"..\"7\" (DECISIONS.md §3.1)");
    }
    return parse_indexed(c, o, "cr", PPC_E_CR0, 8, present, value);
}

static int parse_mem_array(vctx *c, const json_value *a, const char *key,
                           ppc_ranges *out)
{
    size_t i;
    if (!json_is(a, JSON_ARRAY)) {
        return verr(c, "%s: expected an array of {\"addr\",\"bytes\"}", key);
    }
    for (i = 0; i < json_arr_len(a); i++) {
        const json_value *e = json_arr_get(a, i);
        const json_value *ja, *jb;
        uint64_t          addr;
        unsigned char    *bytes = NULL;
        size_t            len = 0;
        const char       *bs;

        if (!json_is(e, JSON_OBJECT)) {
            return verr(c, "%s[%lu]: expected an object", key,
                        (unsigned long)i);
        }
        ja = json_obj_get(e, "addr");
        jb = json_obj_get(e, "bytes");
        if (ja == NULL || jb == NULL || json_obj_len(e) != 2) {
            return verr(c, "%s[%lu]: expected exactly the keys \"addr\" and "
                           "\"bytes\"", key, (unsigned long)i);
        }
        if (want_hex(c, ja, "mem addr", 32, &addr) != 0) {
            return -1;
        }
        bs = json_string(jb);
        if (bs == NULL) {
            return verr(c, "%s[%lu].bytes: expected a hex string", key,
                        (unsigned long)i);
        }
        if (hex_parse_bytes(bs, &bytes, &len) != 0) {
            return verr(c, "%s[%lu].bytes: malformed hex byte string "
                           "(an even number of hex digits, no 0x prefix)",
                        key, (unsigned long)i);
        }
        if (len == 0) {
            free(bytes);
            return verr(c, "%s[%lu].bytes: empty", key, (unsigned long)i);
        }
        if (len > MAX_MEM_ENTRY) {
            free(bytes);
            return verr(c, "%s[%lu].bytes: %lu bytes exceeds the %lu-byte "
                           "per-entry limit", key, (unsigned long)i,
                        (unsigned long)len, (unsigned long)MAX_MEM_ENTRY);
        }
        /* FORMAT.md §7.2: every mem byte lies inside the test window. */
        if (!in_window(c, (uint32_t)addr, (uint64_t)len)) {
            free(bytes);
            return verr(c, "%s[%lu]: 0x%08lX+%lu is outside the test memory "
                           "window 0x%08lX+0x%lX (FORMAT.md §7.2)",
                        key, (unsigned long)i, (unsigned long)addr,
                        (unsigned long)len, (unsigned long)c->window.base,
                        (unsigned long)c->window.size);
        }
        /* Overlapping entries would make "the value at this address" depend
         * on entry order, which a specification cannot afford. */
        {
            size_t j;
            for (j = 0; j < len; j++) {
                if (ppc_ranges_contain(out, (uint32_t)(addr + j), NULL)) {
                    free(bytes);
                    return verr(c, "%s[%lu]: byte range overlaps an earlier "
                                   "entry at 0x%08lX", key, (unsigned long)i,
                                (unsigned long)(addr + j));
                }
            }
        }
        ranges_add(out, (uint32_t)addr, len, bytes);
    }
    return 0;
}

/* ------------------------------------------------------------- one state */

static int parse_state(vctx *c, const json_value *o, const char *which,
                       unsigned char *present, uint64_t *value,
                       ppc_ranges *mem)
{
    static const struct {
        const char *key;
        int         id;
    } scalars[] = {
        { "cia", PPC_E_CIA },     { "nia", PPC_E_NIA },
        { "lr", PPC_E_LR },       { "ctr", PPC_E_CTR },
        { "msr", PPC_E_MSR },     { "srr0", PPC_E_SRR0 },
        { "srr1", PPC_E_SRR1 },   { "dar", PPC_E_DAR },
        { "dsisr", PPC_E_DSISR }, { "dec", PPC_E_DEC },
        { "rtcu", PPC_E_RTCU },   { "rtcl", PPC_E_RTCL },
        { "sdr1", PPC_E_SDR1 },   { "ear", PPC_E_EAR },
        { "mq", PPC_E_MQ },       { "hid0", PPC_E_HID0 },
        { "hid1", PPC_E_HID1 },   { "iabr", PPC_E_IABR },
        { "dabr", PPC_E_DABR },   { "pir", PPC_E_PIR },
        /* The post-601 cores' own scalars.  Listed unconditionally; whether
         * the FILE may name one is decided by the active core, below. */
        { "tbu", PPC_E_TBU },     { "tbl", PPC_E_TBL },
        { "dmiss", PPC_E_DMISS }, { "imiss", PPC_E_IMISS },
        { "dcmp", PPC_E_DCMP },   { "icmp", PPC_E_ICMP },
        { "hash1", PPC_E_HASH1 }, { "hash2", PPC_E_HASH2 },
        { "rpa", PPC_E_RPA },
        { "mmcr0", PPC_E_MMCR0 }, { "mmcr1", PPC_E_MMCR1 },
        { "pmc1", PPC_E_PMC1 },   { "pmc2", PPC_E_PMC2 },
        { "pmc3", PPC_E_PMC3 },   { "pmc4", PPC_E_PMC4 },
        { "sia", PPC_E_SIA },     { "sda", PPC_E_SDA },
        { "l2cr", PPC_E_L2CR },   { "thrm1", PPC_E_THRM1 },
        { "thrm2", PPC_E_THRM2 }, { "thrm3", PPC_E_THRM3 },
        { "ictc", PPC_E_ICTC }
    };
    size_t i;

    if (!json_is(o, JSON_OBJECT)) {
        return verr(c, "%s: expected an object", which);
    }

    for (i = 0; i < json_obj_len(o); i++) {
        const char       *k = json_obj_key(o, i);
        const json_value *v = json_obj_val(o, i);
        size_t            j;
        int               handled = 0;

        for (j = 0; j < sizeof(scalars) / sizeof(scalars[0]); j++) {
            if (strcmp(k, scalars[j].key) == 0) {
                uint64_t x;
                char     what[64];
                snprintf(what, sizeof(what), "%s.%s", which, k);
                if (want_hex(c, v, what, ppc_elems[scalars[j].id].bits,
                             &x) != 0) {
                    return -1;
                }
                set_elem(present, value, scalars[j].id, x);
                handled = 1;
                break;
            }
        }
        if (handled) {
            continue;
        }

        if (strcmp(k, "gpr") == 0) {
            if (parse_indexed(c, v, "gpr", PPC_E_GPR0, 32, present, value)) {
                return -1;
            }
        } else if (strcmp(k, "fpr") == 0) {
            if (parse_indexed(c, v, "fpr", PPC_E_FPR0, 32, present, value)) {
                return -1;
            }
        } else if (strcmp(k, "sprg") == 0) {
            if (parse_indexed(c, v, "sprg", PPC_E_SPRG0, 4, present, value)) {
                return -1;
            }
        } else if (strcmp(k, "sr") == 0) {
            if (parse_indexed(c, v, "sr", PPC_E_SR0, 16, present, value)) {
                return -1;
            }
        } else if (strcmp(k, "ibatu") == 0) {
            if (parse_indexed(c, v, "ibatu", PPC_E_IBATU0, 4, present, value)) {
                return -1;
            }
        } else if (strcmp(k, "ibatl") == 0) {
            if (parse_indexed(c, v, "ibatl", PPC_E_IBATL0, 4, present, value)) {
                return -1;
            }
        } else if (strcmp(k, "dbatu") == 0) {
            if (parse_indexed(c, v, "dbatu", PPC_E_DBATU0, 4, present, value)) {
                return -1;
            }
        } else if (strcmp(k, "dbatl") == 0) {
            if (parse_indexed(c, v, "dbatl", PPC_E_DBATL0, 4, present, value)) {
                return -1;
            }
        } else if (strcmp(k, "batu") == 0) {
            if (parse_indexed(c, v, "batu", PPC_E_BATU0, 4, present, value)) {
                return -1;
            }
        } else if (strcmp(k, "batl") == 0) {
            if (parse_indexed(c, v, "batl", PPC_E_BATL0, 4, present, value)) {
                return -1;
            }
        } else if (strcmp(k, "cr") == 0) {
            if (parse_cr(c, v, present, value) != 0) {
                return -1;
            }
        } else if (strcmp(k, "xer") == 0) {
            if (parse_fields(c, v, "xer", "xer.", PPC_E_XER_FIRST,
                             PPC_E_XER_LAST, present, value) != 0) {
                return -1;
            }
        } else if (strcmp(k, "fpscr") == 0) {
            if (parse_fields(c, v, "fpscr", "fpscr.", PPC_E_FPSCR_FIRST,
                             PPC_E_FPSCR_LAST, present, value) != 0) {
                return -1;
            }
        } else if (strcmp(k, "reservation") == 0) {
            const json_value *jv;
            if (!json_is(v, JSON_OBJECT)) {
                return verr(c, "%s.reservation: expected {\"valid\": bool}",
                            which);
            }
            jv = json_obj_get(v, "valid");
            if (!json_is(jv, JSON_BOOL)) {
                return verr(c, "%s.reservation: \"valid\" must be a boolean",
                            which);
            }
            /* FORMAT.md §3.4: there is no reserved address in v1, and a v1
             * reader MUST reject one.  The 601 performs a conditional store
             * on the existence of a reservation regardless of address, so the
             * field would be unfalsifiable. */
            if (json_obj_get(v, "addr") != NULL) {
                return verr(c, "%s.reservation: \"addr\" is not permitted in "
                               "format 1.0 (FORMAT.md §3.4)", which);
            }
            if (json_obj_len(v) != 1 && !c->lenient) {
                return verr(c, "%s.reservation: only \"valid\" is permitted",
                            which);
            }
            set_elem(present, value, PPC_E_RESERVATION,
                     jv->u.boolean ? 1u : 0u);
        } else if (strcmp(k, "mem") == 0) {
            char what[32];
            snprintf(what, sizeof(what), "%s.mem", which);
            if (parse_mem_array(c, v, what, mem) != 0) {
                return -1;
            }
        } else {
            char where[24];
            snprintf(where, sizeof(where), "%s", which);
            if (unknown_key(c, where, k) != 0) {
                return -1;
            }
        }
    }
    /* FORMAT.md §4.2: `cia` is an initial-only key and `nia` a final-only
     * key.  The pre-step NIA is consumed as the fetch pointer, so a vector
     * restating it would be meaningless; the post-step CIA is by definition
     * initial.cia, so restating it invites disagreement with emulators that
     * keep a single program counter. */
    if (strcmp(which, "initial") == 0 && present[PPC_E_NIA]) {
        return verr(c, "initial.nia is not permitted: the runner points the "
                       "machine at initial.cia (FORMAT.md §4.2)");
    }
    if (strcmp(which, "final") == 0 && present[PPC_E_CIA]) {
        return verr(c, "final.cia is not permitted: after the step cia is "
                       "initial.cia by definition (FORMAT.md §4.2)");
    }
    return 0;
}

/* --------------------------------------------------------- element names */

/* Parses `mem:0xADDR+N`.  Returns 1 if it is a memory name (and fills addr /
 * len), 0 if it is not a memory name at all, -1 if it is malformed. */
static int parse_mem_name(const char *s, uint32_t *addr, uint32_t *len)
{
    const char *plus;
    char        buf[32];
    uint64_t    a;
    long        n;
    char       *end;
    size_t      alen;

    if (strncmp(s, "mem:", 4) != 0) {
        return 0;
    }
    plus = strchr(s + 4, '+');
    if (plus == NULL) {
        return -1;
    }
    alen = (size_t)(plus - (s + 4));
    if (alen == 0 || alen >= sizeof(buf)) {
        return -1;
    }
    memcpy(buf, s + 4, alen);
    buf[alen] = '\0';
    if (hex_parse_uint(buf, 32, &a) != 0) {
        return -1;
    }
    if (plus[1] == '\0') {
        return -1;
    }
    n = strtol(plus + 1, &end, 10);
    if (*end != '\0' || n <= 0 || (uint32_t)n > MAX_MEM_RANGE_LEN) {
        return -1;
    }
    *addr = (uint32_t)a;
    *len = (uint32_t)n;
    return 1;
}

/* Validates one flat element name from `reads`/`writes`/`undefined`.
 * `elem_out` receives the element id, or -1 for a memory range (whose
 * addr/len are then set). */
static int parse_flat_name(vctx *c, const char *listname, const char *s,
                           int *elem_out, uint32_t *addr, uint32_t *len)
{
    int r = parse_mem_name(s, addr, len);
    if (r < 0) {
        return verr(c, "%s: malformed memory element name \"%s\" "
                       "(expected mem:0xADDR+N, N decimal bytes)",
                    listname, s);
    }
    if (r == 1) {
        *elem_out = -1;
        return 0;
    }
    *elem_out = ppc_elem_by_name(s);
    if (*elem_out < 0) {
        return verr(c, "%s: unknown element name \"%s\" "
                       "(see DECISIONS.md §3.2)", listname, s);
    }
    return 0;
}

static int parse_name_list(vctx *c, const json_value *a, const char *listname,
                           char ***out, size_t *nout)
{
    size_t i, n;
    char **v;

    if (!json_is(a, JSON_ARRAY)) {
        return verr(c, "%s: expected an array of element names", listname);
    }
    n = json_arr_len(a);
    v = xcalloc(n ? n : 1, sizeof(*v));
    for (i = 0; i < n; i++) {
        const char *s = json_string(json_arr_get(a, i));
        int         id;
        uint32_t    addr, len;
        if (s == NULL) {
            goto bad;
        }
        if (parse_flat_name(c, listname, s, &id, &addr, &len) != 0) {
            goto fail;
        }
        v[i] = xstrdup(s);
    }
    *out = v;
    *nout = n;
    return 0;

bad:
    verr(c, "%s: array entries must be strings", listname);
fail:
    for (i = 0; i < n; i++) {
        free(v[i]);
    }
    free(v);
    return -1;
}

/* ------------------------------------------------------------ accesses */

static int parse_accesses(vctx *c, const json_value *a, ppc_vector *vec)
{
    size_t i, n;

    if (!json_is(a, JSON_ARRAY)) {
        return verr(c, "accesses: expected an array");
    }
    n = json_arr_len(a);
    vec->acc = xcalloc(n ? n : 1, sizeof(*vec->acc));
    for (i = 0; i < n; i++) {
        const json_value *e = json_arr_get(a, i);
        const json_value *jw;
        uint64_t          addr;
        uint64_t          width;
        const char       *kind;
        size_t            j;

        if (!json_is(e, JSON_OBJECT)) {
            return verr(c, "accesses[%lu]: expected an object", (unsigned long)i);
        }
        for (j = 0; j < json_obj_len(e); j++) {
            const char *k = json_obj_key(e, j);
            if (strcmp(k, "kind") != 0 && strcmp(k, "addr") != 0 &&
                strcmp(k, "width") != 0) {
                char where[32];
                snprintf(where, sizeof(where), "accesses[%lu]",
                         (unsigned long)i);
                if (unknown_key(c, where, k) != 0) {
                    return -1;
                }
            }
        }
        if (want_hex(c, json_obj_get(e, "addr"), "accesses.addr", 32,
                     &addr) != 0) {
            return -1;
        }
        /* FORMAT.md §4.5: width is a JSON number, one of the widths the
         * model's phys_read/phys_write accept. */
        jw = json_obj_get(e, "width");
        if (!json_is(jw, JSON_NUMBER)) {
            return verr(c, "accesses[%lu]: \"width\" must be a number "
                           "(1, 2, 4 or 8)", (unsigned long)i);
        }
        width = (uint64_t)jw->u.number;
        if ((double)width != jw->u.number ||
            (width != 1 && width != 2 && width != 4 && width != 8)) {
            return verr(c, "accesses[%lu].width: must be 1, 2, 4 or 8",
                        (unsigned long)i);
        }
        kind = json_string(json_obj_get(e, "kind"));
        if (kind == NULL) {
            return verr(c, "accesses[%lu]: \"kind\" is required",
                        (unsigned long)i);
        }
        if (strcmp(kind, "read") == 0) {
            vec->acc[i].kind = PPC_ACC_READ;
        } else if (strcmp(kind, "write") == 0) {
            vec->acc[i].kind = PPC_ACC_WRITE;
        } else if (c->lenient) {
            vec->acc[i].kind = PPC_ACC_UNSPEC;
        } else {
            /* Instruction fetch is deliberately never listed (FORMAT.md
             * §4.5): every vector implies it, and an IUT that prefetches or
             * fills a cache line is still conforming. */
            return verr(c, "accesses[%lu].kind: expected \"read\" or "
                           "\"write\" (fetch is never listed)",
                        (unsigned long)i);
        }
        vec->acc[i].addr = (uint32_t)addr;
        vec->acc[i].width = (uint32_t)width;
    }
    vec->nacc = n;
    return 0;
}

/* ----------------------------------------------------------- exception */

/* The `exception` object is redundant with `final`, not authoritative
 * (FORMAT.md §4.6): `final` is what the runner compares against, and the
 * object exists so a human can see at a glance which exception is expected.
 *
 * The consistency rules of §4.6 are normative on the emitter, and checking
 * them here is cheap insurance: a vector whose `exception` and `final`
 * disagree is broken in a way that would otherwise pass silently, since only
 * `final` is compared. */
static int check_exception(vctx *c, const json_value *e, ppc_vector *v)
{
    static const struct {
        const char *key;
        int         id;
        int         nullable;
    } map[] = {
        { "vector",    PPC_E_NIA,   0 },
        { "srr0",      PPC_E_SRR0,  0 },
        { "srr1",      PPC_E_SRR1,  0 },
        { "dar",       PPC_E_DAR,   1 },
        { "dsisr",     PPC_E_DSISR, 1 },
        { "msr_after", PPC_E_MSR,   0 }
    };
    size_t i;

    if (!json_is(e, JSON_OBJECT)) {
        return verr(c, "exception: expected an object or null");
    }
    for (i = 0; i < json_obj_len(e); i++) {
        const char *k = json_obj_key(e, i);
        size_t      j;
        int         known = 0;
        for (j = 0; j < sizeof(map) / sizeof(map[0]); j++) {
            if (strcmp(k, map[j].key) == 0) {
                known = 1;
                break;
            }
        }
        if (!known && unknown_key(c, "exception", k) != 0) {
            return -1;
        }
    }
    for (i = 0; i < sizeof(map) / sizeof(map[0]); i++) {
        const json_value *jv = json_obj_get(e, map[i].key);
        const char       *fin_name = ppc_elems[map[i].id].name;
        uint64_t          x;
        char              what[48];

        if (jv == NULL) {
            return verr(c, "exception: missing \"%s\"", map[i].key);
        }
        if (json_is(jv, JSON_NULL)) {
            if (!map[i].nullable) {
                return verr(c, "exception.%s must not be null", map[i].key);
            }
            /* Nothing was written, so the untouched rule applies and `final`
             * must not mention it. */
            if (v->fin_present[map[i].id]) {
                return verr(c, "exception.%s is null but final.%s is present",
                            map[i].key, fin_name);
            }
            continue;
        }
        snprintf(what, sizeof(what), "exception.%s", map[i].key);
        if (want_hex(c, jv, what, 32, &x) != 0) {
            return -1;
        }
        if (!v->fin_present[map[i].id]) {
            return verr(c, "exception.%s is 0x%08lX but final.%s is absent "
                           "(FORMAT.md §4.6)", map[i].key, (unsigned long)x,
                        fin_name);
        }
        if (v->fin_value[map[i].id] != x) {
            return verr(c, "exception.%s (0x%08lX) contradicts final.%s "
                           "(0x%08lX)", map[i].key, (unsigned long)x,
                        fin_name, (unsigned long)v->fin_value[map[i].id]);
        }
    }
    v->has_exception = 1;
    return 0;
}

/* ------------------------------------------------------------ one vector */

static int parse_vector(vctx *c, const json_value *o, ppc_vector *v)
{
    static const char *known[] = {
        "name", "opcode", "asm", "initial", "final", "reads", "writes",
        "undefined", "exception", "flags", "accesses"
    };
    const json_value *jv;
    size_t            i;
    uint64_t          op;

    if (!json_is(o, JSON_OBJECT)) {
        return verr(c, "expected an object");
    }
    for (i = 0; i < json_obj_len(o); i++) {
        const char *k = json_obj_key(o, i);
        size_t      j;
        int         ok = 0;
        for (j = 0; j < sizeof(known) / sizeof(known[0]); j++) {
            if (strcmp(k, known[j]) == 0) {
                ok = 1;
                break;
            }
        }
        if (!ok && unknown_key(c, "vector", k) != 0) {
            return -1;
        }
    }

    jv = json_obj_get(o, "name");
    if (jv == NULL) {
        return verr(c, "missing \"name\"");
    }
    if (json_string(jv) == NULL) {
        return verr(c, "\"name\" must be a string");
    }
    v->name = xstrdup(json_string(jv));
    c->vname = v->name;
    jv = json_obj_get(o, "asm");
    if (jv != NULL) {
        if (json_string(jv) == NULL) {
            return verr(c, "\"asm\" must be a string");
        }
        v->asm_text = xstrdup(json_string(jv));
    }

    jv = json_obj_get(o, "opcode");
    if (jv == NULL) {
        return verr(c, "missing \"opcode\"");
    }
    if (want_hex(c, jv, "opcode", 32, &op) != 0) {
        return -1;
    }
    v->opcode = (uint32_t)op;

    jv = json_obj_get(o, "initial");
    if (jv == NULL) {
        return verr(c, "missing \"initial\"");
    }
    if (parse_state(c, jv, "initial", v->init_present, v->init_value,
                    &v->init_mem) != 0) {
        return -1;
    }
    jv = json_obj_get(o, "final");
    if (jv == NULL) {
        return verr(c, "missing \"final\"");
    }
    if (parse_state(c, jv, "final", v->fin_present, v->fin_value,
                    &v->fin_mem) != 0) {
        return -1;
    }

    if (!v->init_present[PPC_E_CIA]) {
        return verr(c, "initial.cia is required: it is where the runner places "
                       "the opcode (decision D1)");
    }
    if (!v->init_present[PPC_E_MSR]) {
        return verr(c, "initial.msr is required on every vector: every step "
                       "reads it for IT/DT/PR/FP/EE/EP (FORMAT.md §3)");
    }
    if (!v->fin_present[PPC_E_NIA]) {
        return verr(c, "final.nia is required: it is where the machine went");
    }
    /* FORMAT.md §7.2: cia is 4-byte aligned and its four opcode bytes lie
     * inside the window. */
    if ((v->init_value[PPC_E_CIA] & 3u) != 0) {
        return verr(c, "initial.cia 0x%08lX is not 4-byte aligned",
                    (unsigned long)v->init_value[PPC_E_CIA]);
    }
    if (!in_window(c, (uint32_t)v->init_value[PPC_E_CIA], 4)) {
        return verr(c, "initial.cia 0x%08lX+4 is outside the test memory "
                       "window 0x%08lX+0x%lX (FORMAT.md §7.2)",
                    (unsigned long)v->init_value[PPC_E_CIA],
                    (unsigned long)c->window.base,
                    (unsigned long)c->window.size);
    }
    /* FORMAT.md §3.5 / §5: the opcode bytes are placed by the runner, so
     * initial.mem must not also carry them. */
    for (i = 0; i < 4; i++) {
        uint32_t a = (uint32_t)(v->init_value[PPC_E_CIA] + i);
        if (ppc_ranges_contain(&v->init_mem, a, NULL)) {
            return verr(c, "initial.mem covers 0x%08lX, inside the four "
                           "opcode bytes at cia, which the runner places "
                           "itself (decision D1)", (unsigned long)a);
        }
    }

    jv = json_obj_get(o, "reads");
    if (jv != NULL &&
        parse_name_list(c, jv, "reads", &v->reads, &v->nreads) != 0) {
        return -1;
    }
    jv = json_obj_get(o, "writes");
    if (jv != NULL &&
        parse_name_list(c, jv, "writes", &v->writes, &v->nwrites) != 0) {
        return -1;
    }

    jv = json_obj_get(o, "undefined");
    if (jv == NULL) {
        return verr(c, "missing \"undefined\" (it may be empty, but the key "
                       "is required)");
    }
    if (!json_is(jv, JSON_ARRAY)) {
        return verr(c, "\"undefined\": expected an array");
    }
    for (i = 0; i < json_arr_len(jv); i++) {
        const char *s = json_string(json_arr_get(jv, i));
        int         id;
        uint32_t    addr, len;
        if (s == NULL) {
            return verr(c, "\"undefined\": entries must be strings");
        }
        if (parse_flat_name(c, "undefined", s, &id, &addr, &len) != 0) {
            return -1;
        }
        /* FORMAT.md §4.8: stating a value and stating that no value is
         * defined are contradictory. */
        if (id >= 0) {
            if (v->fin_present[id]) {
                return verr(c, "\"%s\" is listed in both final and undefined",
                            s);
            }
            v->undef[id] = 1;
        } else {
            uint32_t j;
            for (j = 0; j < len; j++) {
                if (ppc_ranges_contain(&v->fin_mem, addr + j, NULL)) {
                    return verr(c, "undefined \"%s\" overlaps final.mem at "
                                   "0x%08lX", s, (unsigned long)(addr + j));
                }
            }
            ranges_add(&v->undef_mem, addr, len, NULL);
        }
    }

    jv = json_obj_get(o, "accesses");
    if (jv != NULL && parse_accesses(c, jv, v) != 0) {
        return -1;
    }

    jv = json_obj_get(o, "exception");
    if (jv == NULL) {
        return verr(c, "missing \"exception\" (use null when the instruction "
                       "does not trap; an absent key is an error)");
    }
    if (!json_is(jv, JSON_NULL) && check_exception(c, jv, v) != 0) {
        return -1;
    }

    jv = json_obj_get(o, "flags");
    if (jv == NULL) {
        return verr(c, "missing \"flags\"");
    }
    if (!json_is(jv, JSON_OBJECT)) {
        return verr(c, "\"flags\": expected an object");
    }
    {
        /* flags is the format's designated extension point: unknown members
         * MUST be ignored, not rejected (FORMAT.md §4.9, RUNNING.md §7). */
        const json_value *t = json_obj_get(jv, "timing");
        if (t == NULL) {
            return verr(c, "flags.timing is required");
        }
        if (!json_is(t, JSON_BOOL)) {
            return verr(c, "flags.timing must be a boolean");
        }
        v->timing = t->u.boolean;
    }
    if (!v->timing) {
        static const int timers[3] = { PPC_E_DEC, PPC_E_RTCU, PPC_E_RTCL };
        for (i = 0; i < 3; i++) {
            if (v->init_present[timers[i]] || v->fin_present[timers[i]]) {
                return verr(c, "%s is listed but flags.timing is false "
                               "(FORMAT.md §4.9)", ppc_elems[timers[i]].name);
            }
        }
    }
    return 0;
}

/* --------------------------------------------------------- provenance */

static int parse_provenance(vctx *c, const json_value *o, ppc_provenance *p)
{
    static const char *known[] = {
        "generator", "model", "seed", "generated", "mem_window", "tier",
        "normative", "instruction", "count"
    };
    const json_value *jv;
    size_t            i;

    p->window.base = PPC_DEFAULT_WINDOW_BASE;
    p->window.size = PPC_DEFAULT_WINDOW_SIZE;
    p->have_window = 0;
    p->normative = 1;
    p->family = PPC_FAMILY_CORE;

    if (!json_is(o, JSON_OBJECT)) {
        return verr(c, "\"provenance\": expected an object");
    }
    for (i = 0; i < json_obj_len(o); i++) {
        const char *k = json_obj_key(o, i);
        size_t      j;
        int         ok = 0;
        for (j = 0; j < sizeof(known) / sizeof(known[0]); j++) {
            if (strcmp(k, known[j]) == 0) {
                ok = 1;
                break;
            }
        }
        if (!ok && unknown_key(c, "provenance", k) != 0) {
            return -1;
        }
    }

    jv = json_obj_get(o, "mem_window");
    if (jv != NULL) {
        uint64_t base, size;
        if (!json_is(jv, JSON_OBJECT)) {
            return verr(c, "provenance.mem_window: expected an object");
        }
        if (want_hex(c, json_obj_get(jv, "base"), "mem_window.base", 32,
                     &base) != 0 ||
            want_hex(c, json_obj_get(jv, "size"), "mem_window.size", 32,
                     &size) != 0) {
            return -1;
        }
        if (size == 0) {
            return verr(c, "provenance.mem_window.size must be non-zero");
        }
        p->window.base = (uint32_t)base;
        p->window.size = (uint32_t)size;
        p->have_window = 1;
    }

    jv = json_obj_get(o, "normative");
    if (jv != NULL) {
        if (!json_is(jv, JSON_BOOL)) {
            return verr(c, "provenance.normative must be a boolean");
        }
        p->normative = jv->u.boolean;
    }

    if (json_string(json_obj_get(o, "tier")) != NULL) {
        p->tier = xstrdup(json_string(json_obj_get(o, "tier")));
        /* The family — which envelope applies — follows the tier
         * (RUNNING.md §3). */
        if (strcmp(p->tier, "mmu") == 0) {
            p->family = PPC_FAMILY_MMU;
        }
    }
    if (json_string(json_obj_get(o, "instruction")) != NULL) {
        p->instruction = xstrdup(json_string(json_obj_get(o, "instruction")));
    }
    if (json_string(json_obj_get(o, "seed")) != NULL) {
        p->seed = xstrdup(json_string(json_obj_get(o, "seed")));
    }
    jv = json_obj_get(o, "model");
    if (jv != NULL && json_string(json_obj_get(jv, "commit")) != NULL) {
        p->model_commit = xstrdup(json_string(json_obj_get(jv, "commit")));
    }
    /* Which core produced these vectors.  Absent means p601: every file
     * released before the model covered more than one core is a 601 file
     * (FORMAT.md §8), so defaulting keeps them all readable.  A name this
     * runner does not know is an error rather than a default, because
     * guessing would compare the wrong set of state. */
    p->core = PPC_CORE_DEFAULT;
    if (jv != NULL && json_string(json_obj_get(jv, "core")) != NULL) {
        const char *cn = json_string(json_obj_get(jv, "core"));
        p->core = ppc_core_by_name(cn);
        if (p->core == (ppc_core)0) {
            return verr(c, "provenance.model.core: unknown core \"%s\"", cn);
        }
    }
    jv = json_obj_get(o, "generator");
    if (jv != NULL && json_string(json_obj_get(jv, "version")) != NULL) {
        p->generator_version =
            xstrdup(json_string(json_obj_get(jv, "version")));
    }
    return 0;
}

/* --------------------------------------------------------------- loader */

static char *path_stem(const char *path)
{
    const char *base = path;
    const char *slash;
    size_t      n;
    char       *s;

    for (slash = path; *slash != '\0'; slash++) {
        if (*slash == '/' || *slash == '\\') {
            base = slash + 1;
        }
    }
    n = strlen(base);
    if (n > 3 && strcmp(base + n - 3, ".gz") == 0) {
        n -= 3;
    }
    if (n > 5 && strncmp(base + n - 5, ".json", 5) == 0) {
        n -= 5;
    }
    s = xstrndup(base, n);
    return s;
}

void ppc_vecfile_free(ppc_vecfile *f)
{
    size_t i, j;
    if (f == NULL) {
        return;
    }
    for (i = 0; i < f->nv; i++) {
        ppc_vector *v = &f->v[i];
        free(v->name);
        free(v->asm_text);
        ranges_free(&v->init_mem);
        ranges_free(&v->fin_mem);
        ranges_free(&v->undef_mem);
        for (j = 0; j < v->nreads; j++) {
            free(v->reads[j]);
        }
        free(v->reads);
        for (j = 0; j < v->nwrites; j++) {
            free(v->writes[j]);
        }
        free(v->writes);
        free(v->acc);
    }
    free(f->v);
    free(f->prov.tier);
    free(f->prov.instruction);
    free(f->prov.model_commit);
    free(f->prov.generator_version);
    free(f->prov.seed);
    free(f->path);
    free(f->stem);
    free(f);
}

ppc_vecfile *ppc_vecfile_parse_ex(const char *text, size_t len,
                                  const char *path, int strict,
                                  char *err, size_t errlen)
{
    char              jerr[256];
    json_value       *doc;
    const json_value *jvecs;
    ppc_vecfile      *f;
    vctx              c;
    size_t            i;

    c.err = err;
    c.errlen = errlen;
    c.path = path;
    c.vindex = -1;
    c.vname = NULL;
    c.lenient = 0;
    c.strict = strict;
    c.window.base = PPC_DEFAULT_WINDOW_BASE;
    c.window.size = PPC_DEFAULT_WINDOW_SIZE;

    doc = json_parse(text, len, jerr, sizeof(jerr));
    if (doc == NULL) {
        verr(&c, "%s", jerr);
        return NULL;
    }
    if (!json_is(doc, JSON_OBJECT)) {
        verr(&c, "top level must be an object with \"format\", "
                 "\"provenance\" and \"vectors\"");
        json_free(doc);
        return NULL;
    }

    f = xcalloc(1, sizeof(*f));
    f->path = xstrdup(path ? path : "<input>");
    f->stem = path_stem(path ? path : "input");

    /* RUNNING.md §2 step 1: refuse an unimplemented MAJOR by name; accept a
     * higher MINOR and ignore keys we do not recognize. */
    {
        const char *fv = json_string(json_obj_get(doc, "format"));
        char       *end;
        long        maj, min;
        if (fv == NULL) {
            verr(&c, "missing \"format\" (expected \"%d.%d\")",
                 PPC_FORMAT_MAJOR, PPC_FORMAT_MINOR);
            goto fail;
        }
        maj = strtol(fv, &end, 10);
        if (end == fv || *end != '.') {
            verr(&c, "malformed format version \"%s\" (expected MAJOR.MINOR)",
                 fv);
            goto fail;
        }
        {
            const char *m = end + 1;
            min = strtol(m, &end, 10);
            if (end == m || *end != '\0' || maj < 0 || min < 0) {
                verr(&c, "malformed format version \"%s\" "
                         "(expected MAJOR.MINOR)", fv);
                goto fail;
            }
        }
        if (maj != PPC_FORMAT_MAJOR) {
            verr(&c, "unsupported format version \"%s\": this runner "
                     "implements format %d.%d and cannot read major version "
                     "%ld", fv, PPC_FORMAT_MAJOR, PPC_FORMAT_MINOR, maj);
            goto fail;
        }
        f->fmt_major = (int)maj;
        f->fmt_minor = (int)min;
        c.lenient = (min > PPC_FORMAT_MINOR);
    }

    for (i = 0; i < json_obj_len(doc); i++) {
        const char *k = json_obj_key(doc, i);
        if (strcmp(k, "format") != 0 && strcmp(k, "provenance") != 0 &&
            strcmp(k, "vectors") != 0) {
            if (unknown_key(&c, "top level", k) != 0) {
                goto fail;
            }
        }
    }

    if (json_obj_get(doc, "provenance") == NULL) {
        verr(&c, "missing \"provenance\"");
        goto fail;
    }
    if (parse_provenance(&c, json_obj_get(doc, "provenance"), &f->prov) != 0) {
        goto fail;
    }
    c.window = f->prov.window;

    jvecs = json_obj_get(doc, "vectors");
    if (!json_is(jvecs, JSON_ARRAY)) {
        verr(&c, "\"vectors\" must be an array");
        goto fail;
    }
    f->nv = json_arr_len(jvecs);
    f->v = xcalloc(f->nv ? f->nv : 1, sizeof(*f->v));
    for (i = 0; i < f->nv; i++) {
        c.vindex = (long)i;
        c.vname = NULL;
        if (parse_vector(&c, json_arr_get(jvecs, i), &f->v[i]) != 0) {
            /* Make sure everything parsed so far is released. */
            f->nv = i + 1;
            goto fail;
        }
    }
    json_free(doc);
    return f;

fail:
    json_free(doc);
    ppc_vecfile_free(f);
    return NULL;
}

static char *read_all(const char *path, size_t *outlen, char *err,
                      size_t errlen)
{
    gzFile  gz;
    char   *buf;
    size_t  cap = 1 << 16;
    size_t  len = 0;

    gz = gzopen(path, "rb");
    if (gz == NULL) {
        snprintf(err, errlen, "%s: cannot open", path);
        return NULL;
    }
    buf = xmalloc(cap);
    for (;;) {
        int n;
        if (len == cap) {
            if (cap >= MAX_FILE_BYTES) {
                snprintf(err, errlen, "%s: file exceeds the %lu-byte limit",
                         path, (unsigned long)MAX_FILE_BYTES);
                free(buf);
                gzclose(gz);
                return NULL;
            }
            cap *= 2;
            buf = xrealloc(buf, cap);
        }
        n = gzread(gz, buf + len, (unsigned)(cap - len));
        if (n < 0) {
            int         gzerrno = 0;
            const char *m = gzerror(gz, &gzerrno);
            snprintf(err, errlen, "%s: read error: %s", path,
                     m ? m : "unknown");
            free(buf);
            gzclose(gz);
            return NULL;
        }
        if (n == 0) {
            break;
        }
        len += (size_t)n;
    }
    gzclose(gz);
    *outlen = len;
    return buf;
}

ppc_vecfile *ppc_vecfile_parse(const char *text, size_t len, const char *path,
                               char *err, size_t errlen)
{
    return ppc_vecfile_parse_ex(text, len, path, 0, err, errlen);
}

ppc_vecfile *ppc_vecfile_load_ex(const char *path, int strict, char *err,
                                 size_t errlen)
{
    size_t       len = 0;
    char        *text;
    ppc_vecfile *f;

    if (err != NULL && errlen > 0) {
        err[0] = '\0';
    }
    text = read_all(path, &len, err, errlen);
    if (text == NULL) {
        return NULL;
    }
    f = ppc_vecfile_parse_ex(text, len, path, strict, err, errlen);
    free(text);
    return f;
}

ppc_vecfile *ppc_vecfile_load(const char *path, char *err, size_t errlen)
{
    return ppc_vecfile_load_ex(path, 0, err, errlen);
}
