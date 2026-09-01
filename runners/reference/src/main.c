/* main.c — the reference runner's command line, replay loop and reports.
 *
 * Usage and the report format are documented in README.md; the normative
 * requirements they implement are in spec/RUNNING.md — §2 (the replay
 * procedure), §3 (the randomization envelope), §5 (the three output
 * categories), §8 (model-choice is not conformance), §9 (seeds and replays)
 * and §10 (the report format and exit status).
 */
#if !defined(_WIN32)
#define _POSIX_C_SOURCE 200809L
#endif

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "../include/runner.h"
#include "compare.h"
#include "envelope.h"
#include "rng.h"
#include "util.h"
#include "vector.h"

#if !defined(_WIN32)
#include <dirent.h>
#include <sys/stat.h>
#endif

#define RUNNER_VERSION "1.0.0"

/* Exit codes.  RUNNING.md §10: non-zero iff any verdict is `fail` or
 * `unsupported`; zero if every verdict is `pass`, `skip` or `informative`.
 * Load and backend errors get their own code so a broken file is
 * distinguishable from a failing emulator. */
#define EXIT_OK       0
#define EXIT_FAILURES 1
#define EXIT_USAGE    2
#define EXIT_ERROR    3

/* ------------------------------------------------------------- options */

typedef struct {
    uint32_t       addr; /* for memory faults */
    int            elem; /* element id, or -1 for a memory fault */
    uint64_t       value;
    unsigned char *bytes;
    size_t         nbytes;
} fault_spec;

typedef struct {
    uint64_t     seed;
    unsigned     replays;
    const char  *filter;
    int          verbose;
    int          json_report;
    int          randomize;
    unsigned     mem_fill;
    int          fail_fast;
    int          skip_timing;
    int          strict;
    ppc_backend *backend;
    fault_spec  *faults;
    size_t       nfaults;
} options;

/* The verdict vocabulary is normative (RUNNING.md §10). */
typedef enum {
    V_PASS = 0,
    V_FAIL,
    V_SKIP,        /* the runner chose not to run it (e.g. --skip-timing) */
    V_UNSUPPORTED, /* the IUT cannot run it: never reported as a pass     */
    V_INFORMATIVE  /* provenance.normative == false (decision D6)         */
} verdict;

static const char *verdict_name(verdict v)
{
    switch (v) {
    case V_PASS:        return "pass";
    case V_FAIL:        return "fail";
    case V_SKIP:        return "skip";
    case V_UNSUPPORTED: return "unsupported";
    default:            return "informative";
    }
}

typedef struct {
    unsigned long files;
    unsigned long vectors;
    unsigned long executions;
    unsigned long passed;
    unsigned long failed;
    unsigned long skipped;
    unsigned long unsupported;
    unsigned long informative;
    unsigned long informative_disagreed;
    unsigned long filtered;
    unsigned long errors;
} totals;

static void usage(FILE *out)
{
    fputs(
"powerpc-test reference runner " RUNNER_VERSION "  (vector format "
"1.0)\n"
"\n"
"usage: ppc-runner [options] <file-or-directory>...\n"
"\n"
"Replays powerpc-test vectors (.json or .json.gz) through a step() backend and\n"
"checks the three output categories of spec/RUNNING.md §5.  Directories are\n"
"walked recursively.\n"
"\n"
"options:\n"
"  --seed <n>          master seed, decimal or 0x hex.  Default 1.\n"
"  --replays <n>       replays per vector, each with fresh randomized unlisted\n"
"                      state.  Default 4.\n"
"  --filter <mnemonic> only run files whose provenance instruction or file name\n"
"                      matches.\n"
"  --dry-run           shorthand for --backend dry-run.\n"
"  --backend <name>    dry-run | sail | custom.  Default sail.\n"
"  --harness <path>    powerpc-sail's ppc_<core>_harness, built for the core a\n"
"                      vector file's provenance names (default $PPC_HARNESS,\n"
"                      else powerpc-sail/build/ppc_p601_harness).\n"
"  --no-randomize      do not randomize unlisted state.  Weaker, but useful\n"
"                      when reducing a failure to its listed inputs.\n"
"  --mem-fill <n|all>  random bytes per 4 KiB window page each replay, or `all`\n"
"                      for every eligible byte.  Default 32; 0 disables.\n"
"  --skip-timing       skip vectors with flags.timing (what a hardware runner\n"
"                      does); they are reported as skipped, never as passed.\n"
"  --strict            also enforce the emitter-side encoding rules of\n"
"                      FORMAT.md §2 (upper-case, unpadded, `_`).  A reader is\n"
"                      required to tolerate these; use it on generator output.\n"
"  --fault <e>=<v>     self-test aid: corrupt element <e> to <v> after the step,\n"
"                      to prove the comparison engine reports it.  <e> is a flat\n"
"                      name, or mem:0xADDR with <v> a bare hex byte string.\n"
"  --fail-fast         stop at the first failing vector.\n"
"  --json-report       machine-parsable output: one JSON object per non-passing\n"
"                      vector plus a totals object, on stdout.\n"
"  --verbose, -v       report passing vectors too.\n"
"  --version, --help\n"
"\n"
"exit status: 0 = every verdict was pass, skip or informative;\n"
"             1 = at least one fail or unsupported;\n"
"             2 = usage error;  3 = a file could not be loaded or the backend\n"
"             could not run.\n", out);
}

static int parse_u64(const char *s, uint64_t *out)
{
    char              *end;
    unsigned long long v;
    if (s == NULL || *s == '\0') {
        return -1;
    }
    if (s[0] == '0' && (s[1] == 'x' || s[1] == 'X')) {
        v = strtoull(s + 2, &end, 16);
    } else {
        v = strtoull(s, &end, 10);
    }
    if (*end != '\0') {
        return -1;
    }
    *out = (uint64_t)v;
    return 0;
}

/* ------------------------------------------------------- path collection */

typedef struct {
    char **v;
    size_t n, cap;
} pathlist;

static void pathlist_add(pathlist *pl, const char *p)
{
    if (pl->n == pl->cap) {
        pl->cap = pl->cap ? pl->cap * 2 : 16;
        pl->v = xrealloc(pl->v, pl->cap * sizeof(*pl->v));
    }
    pl->v[pl->n++] = xstrdup(p);
}

static int is_vector_name(const char *name)
{
    size_t n = strlen(name);
    if (n > 8 && strcmp(name + n - 8, ".json.gz") == 0) {
        return 1;
    }
    if (n > 5 && strcmp(name + n - 5, ".json") == 0) {
        return 1;
    }
    return 0;
}

static int cmp_str(const void *a, const void *b)
{
    return strcmp(*(char *const *)a, *(char *const *)b);
}

#if !defined(_WIN32)
static int collect(const char *path, pathlist *pl, char *err, size_t errlen)
{
    struct stat st;

    if (stat(path, &st) != 0) {
        snprintf(err, errlen, "%s: cannot stat", path);
        return -1;
    }
    if (S_ISDIR(st.st_mode)) {
        DIR           *d = opendir(path);
        struct dirent *e;
        size_t         first = pl->n;
        if (d == NULL) {
            snprintf(err, errlen, "%s: cannot open directory", path);
            return -1;
        }
        while ((e = readdir(d)) != NULL) {
            char sub[4096];
            if (e->d_name[0] == '.') {
                continue; /* ".", ".." and hidden files */
            }
            if (snprintf(sub, sizeof(sub), "%s/%s", path, e->d_name)
                >= (int)sizeof(sub)) {
                continue;
            }
            if (stat(sub, &st) != 0) {
                continue;
            }
            if (S_ISDIR(st.st_mode)) {
                if (collect(sub, pl, err, errlen) != 0) {
                    closedir(d);
                    return -1;
                }
            } else if (is_vector_name(e->d_name)) {
                pathlist_add(pl, sub);
            }
        }
        closedir(d);
        /* readdir order is unspecified; sort so runs are reproducible. */
        if (pl->n > first) {
            qsort(pl->v + first, pl->n - first, sizeof(*pl->v), cmp_str);
        }
        return 0;
    }
    pathlist_add(pl, path);
    return 0;
}
#else
static int collect(const char *path, pathlist *pl, char *err, size_t errlen)
{
    (void)err;
    (void)errlen;
    pathlist_add(pl, path);
    return 0;
}
#endif

/* ------------------------------------------------------------ reporting */

static void json_escape(FILE *out, const char *s)
{
    fputc('"', out);
    if (s != NULL) {
        for (; *s != '\0'; s++) {
            unsigned char c = (unsigned char)*s;
            switch (c) {
            case '"':  fputs("\\\"", out); break;
            case '\\': fputs("\\\\", out); break;
            case '\n': fputs("\\n", out);  break;
            case '\r': fputs("\\r", out);  break;
            case '\t': fputs("\\t", out);  break;
            default:
                if (c < 0x20) {
                    fprintf(out, "\\u%04X", c);
                } else {
                    fputc((int)c, out);
                }
            }
        }
    }
    fputc('"', out);
}

typedef struct {
    const char       *file;
    size_t            index;
    const ppc_vector *vec;
    unsigned          replay;
    uint64_t          vseed;
    const char       *model_commit;
} vec_ident;

/* One report record.  `d` is NULL unless the verdict came from a comparison
 * that found a difference; `note` is NULL unless there is something to say
 * (an unsupported reason, a skip reason). */
static void report(const options *o, const vec_ident *vi, verdict verd,
                   const ppc_diff *d, const char *note)
{
    const char *name = vi->vec->name ? vi->vec->name : "(unnamed)";

    if (o->json_report) {
        printf("{\"result\":\"%s\",\"file\":", verdict_name(verd));
        json_escape(stdout, vi->file);
        printf(",\"index\":%lu,\"vector\":", (unsigned long)vi->index);
        json_escape(stdout, name);
        printf(",\"opcode\":\"0x%08lX\"", (unsigned long)vi->vec->opcode);
        fputs(",\"asm\":", stdout);
        json_escape(stdout, vi->vec->asm_text);
        printf(",\"replay\":%u,\"seed\":\"0x%016llX\"", vi->replay,
               (unsigned long long)vi->vseed);
        fputs(",\"model_commit\":", stdout);
        json_escape(stdout, vi->model_commit);
        if (d != NULL && !d->ok) {
            fputs(",\"element\":", stdout);
            json_escape(stdout, d->elem);
            fputs(",\"category\":", stdout);
            json_escape(stdout, d->category);
            fputs(",\"expected\":", stdout);
            json_escape(stdout, d->expected);
            fputs(",\"observed\":", stdout);
            json_escape(stdout, d->observed);
            printf(",\"differences\":%lu", d->ndiff);
        }
        if (note != NULL) {
            fputs(",\"note\":", stdout);
            json_escape(stdout, note);
        }
        fputs("}\n", stdout);
        return;
    }

    if (verd == V_PASS) {
        printf("PASS %s:%lu \"%s\" replay %u\n", vi->file,
               (unsigned long)vi->index, name, vi->replay);
        if (o->backend == &ppc_backend_sail) {
            printf("     %s\n", ppc_backend_sail_last_footprint());
        }
        return;
    }
    printf("%-11s %s:%lu \"%s\" replay %u seed 0x%016llX\n",
           verd == V_FAIL ? "FAIL" :
           verd == V_SKIP ? "SKIP" :
           verd == V_UNSUPPORTED ? "UNSUPPORTED" : "INFORMATIVE",
           vi->file, (unsigned long)vi->index, name, vi->replay,
           (unsigned long long)vi->vseed);
    printf("     opcode 0x%08lX%s%s\n", (unsigned long)vi->vec->opcode,
           vi->vec->asm_text ? "  " : "",
           vi->vec->asm_text ? vi->vec->asm_text : "");
    if (d != NULL && !d->ok) {
        printf("     first difference: %s (%s) expected %s observed %s\n",
               d->elem, d->category, d->expected, d->observed);
        printf("     %lu element%s differ in total; model commit %s\n",
               d->ndiff, d->ndiff == 1 ? "" : "s",
               vi->model_commit ? vi->model_commit : "(not recorded)");
    }
    if (note != NULL) {
        printf("     %s\n", note);
    }
}

static void report_error(const options *o, const char *file, const char *msg)
{
    if (o->json_report) {
        fputs("{\"result\":\"error\",\"file\":", stdout);
        json_escape(stdout, file);
        fputs(",\"message\":", stdout);
        json_escape(stdout, msg);
        fputs("}\n", stdout);
    } else {
        fprintf(stderr, "ERROR %s\n", msg);
    }
}

static void report_totals(const options *o, const totals *t)
{
    if (o->json_report) {
        printf("{\"result\":\"summary\",\"files\":%lu,\"vectors\":%lu,"
               "\"replays\":%u,\"executions\":%lu,\"pass\":%lu,\"fail\":%lu,"
               "\"skip\":%lu,\"unsupported\":%lu,\"informative\":%lu,"
               "\"informative_disagreed\":%lu,\"filtered\":%lu,"
               "\"errors\":%lu,\"seed\":\"0x%016llX\",\"backend\":\"%s\","
               "\"randomize\":%s}\n",
               t->files, t->vectors, o->replays, t->executions, t->passed,
               t->failed, t->skipped, t->unsupported, t->informative,
               t->informative_disagreed, t->filtered, t->errors,
               (unsigned long long)o->seed, o->backend->name,
               o->randomize ? "true" : "false");
        return;
    }
    printf("--\nbackend %s  seed 0x%016llX  randomize %s\n",
           o->backend->name, (unsigned long long)o->seed,
           o->randomize ? "on" : "off");
    printf("files %lu  vectors %lu  replays %u  executions %lu\n",
           t->files, t->vectors, o->replays, t->executions);
    printf("pass %lu  fail %lu  skip %lu  unsupported %lu  informative %lu "
           "(%lu disagreed)  filtered %lu  errors %lu\n",
           t->passed, t->failed, t->skipped, t->unsupported, t->informative,
           t->informative_disagreed, t->filtered, t->errors);
}

/* --------------------------------------------------------------- faults */

static int parse_fault(const char *arg, fault_spec *f, char *err, size_t errlen)
{
    const char *eq = strchr(arg, '=');
    char       *name;
    int         rc = 0;

    memset(f, 0, sizeof(*f));
    if (eq == NULL) {
        snprintf(err, errlen, "--fault needs <element>=<value>");
        return -1;
    }
    name = xstrndup(arg, (size_t)(eq - arg));
    if (strncmp(name, "mem:", 4) == 0) {
        uint64_t a;
        if (hex_parse_uint(name + 4, 32, &a) != 0 ||
            hex_parse_bytes(eq + 1, &f->bytes, &f->nbytes) != 0 ||
            f->nbytes == 0) {
            snprintf(err, errlen, "--fault %s: expected mem:0xADDR=<hexbytes>",
                     arg);
            rc = -1;
        } else {
            f->elem = -1;
            f->addr = (uint32_t)a;
        }
    } else {
        f->elem = ppc_elem_by_name(name);
        if (f->elem < 0) {
            snprintf(err, errlen, "--fault: unknown element \"%s\"", name);
            rc = -1;
        } else if (hex_parse_uint(eq + 1, ppc_elems[f->elem].bits,
                                  &f->value) != 0) {
            snprintf(err, errlen, "--fault %s: bad value \"%s\"", name, eq + 1);
            rc = -1;
        }
    }
    free(name);
    return rc;
}

static void apply_faults(const options *o, ppc_state *post)
{
    size_t i;
    for (i = 0; i < o->nfaults; i++) {
        const fault_spec *f = &o->faults[i];
        if (f->elem >= 0) {
            ppc_state_set(post, f->elem, f->value);
        } else {
            ppc_mem_write(&post->mem, f->addr, f->bytes, f->nbytes);
        }
    }
}

/* ------------------------------------------------------------- the loop */

static int filter_matches(const ppc_vecfile *f, const char *filter)
{
    if (filter == NULL) {
        return 1;
    }
    if (f->prov.instruction != NULL &&
        strcmp(f->prov.instruction, filter) == 0) {
        return 1;
    }
    return strcmp(f->stem, filter) == 0;
}

/* Per-vector seed.  RUNNING.md §9: a function of (seed, vector index, replay
 * index) only, so a single failing replay reproduces without re-running the
 * vectors before it.  The file's name is mixed in too, so that two files in
 * one run do not share streams. */
static uint64_t vector_seed(uint64_t master, const char *stem, size_t index,
                            unsigned replay)
{
    return ppc_splitmix64(master
                          ^ ppc_hash_str(stem)
                          ^ ppc_splitmix64((uint64_t)index * 0x2545F491ULL)
                          ^ ppc_splitmix64((uint64_t)replay + 0xA5A5ULL));
}

/* Returns 0 to continue, -1 to stop the whole run. */
static int run_file(const options *o, const char *path, totals *t)
{
    char         err[512];
    ppc_vecfile *f;
    size_t       i;
    ppc_env_cfg  cfg;
    int          stop = 0;

    f = ppc_vecfile_load_ex(path, o->strict, err, sizeof(err));
    if (f == NULL) {
        t->errors++;
        report_error(o, path, err);
        return 0;
    }
    if (!filter_matches(f, o->filter)) {
        t->filtered += f->nv;
        ppc_vecfile_free(f);
        return 0;
    }
    t->files++;

    /* Select this file's core BEFORE any state is built, randomized, sent to
     * the harness or compared: all four walk the element table and must see
     * the same vocabulary the file was written against.  Per-file, because a
     * run may span tiers generated from different cores. */
    ppc_set_active_core(f->prov.core);

    cfg.window = f->prov.window;
    cfg.family = f->prov.family;
    cfg.randomize = o->randomize;
    cfg.mem_fill = o->mem_fill;

    for (i = 0; i < f->nv && !stop; i++) {
        const ppc_vector *v = &f->v[i];
        unsigned          r;
        vec_ident         vi;

        t->vectors++;
        vi.file = path;
        vi.index = i;
        vi.vec = v;
        vi.replay = 0;
        vi.vseed = vector_seed(o->seed, f->stem, i, 0);
        vi.model_commit = f->prov.model_commit;

        /* RUNNING.md §7: a runner that declines a timing vector must report
         * it as skipped, never as passed. */
        if (o->skip_timing && v->timing) {
            t->skipped++;
            report(o, &vi, V_SKIP, NULL,
                   "flags.timing is set and --skip-timing was given");
            continue;
        }

        for (r = 0; r < o->replays; r++) {
            ppc_state pre, post;
            ppc_diff  d;
            int       rc;

            vi.replay = r;
            vi.vseed = vector_seed(o->seed, f->stem, i, r);

            ppc_state_init(&pre);
            ppc_envelope_build(&pre, v, &cfg, vi.vseed);
            ppc_state_init(&post);
            ppc_state_copy(&post, &pre);

            t->executions++;
            rc = o->backend->step(o->backend, v, &pre, &post, err,
                                  sizeof(err));
            if (rc == PPC_STEP_UNSUPPORTED) {
                /* RUNNING.md §5: state the IUT cannot represent is
                 * `unsupported`, never a pass. */
                t->unsupported++;
                report(o, &vi, V_UNSUPPORTED, NULL, err);
                ppc_state_free(&pre);
                ppc_state_free(&post);
                break;
            }
            if (rc != 0) {
                t->errors++;
                report_error(o, path, err);
                ppc_state_free(&pre);
                ppc_state_free(&post);
                ppc_vecfile_free(f);
                return -1; /* a backend that cannot step cannot continue */
            }
            apply_faults(o, &post);

            if (ppc_compare(v, &pre, &post, &d)) {
                if (f->prov.normative) {
                    t->passed++;
                    if (o->verbose) {
                        report(o, &vi, V_PASS, NULL, NULL);
                    }
                } else {
                    t->informative++;
                    if (o->verbose) {
                        report(o, &vi, V_INFORMATIVE, NULL, "agrees");
                    }
                }
                ppc_state_free(&pre);
                ppc_state_free(&post);
                continue;
            }
            if (f->prov.normative) {
                t->failed++;
                report(o, &vi, V_FAIL, &d, NULL);
                if (o->fail_fast) {
                    stop = 1;
                }
            } else {
                /* Decision D6 / RUNNING.md §8: a model-choice disagreement is
                 * information, not a conformance failure, and never affects
                 * the exit status. */
                t->informative++;
                t->informative_disagreed++;
                report(o, &vi, V_INFORMATIVE, &d,
                       "non-normative (provenance.normative = false): "
                       "informative only");
            }
            ppc_state_free(&pre);
            ppc_state_free(&post);
            break; /* one report per vector is enough */
        }
    }
    ppc_vecfile_free(f);
    return stop ? -1 : 0;
}

/* ----------------------------------------------------------------- main */

int main(int argc, char **argv)
{
    options  o;
    totals   t;
    pathlist inputs;
    pathlist files;
    char     err[512];
    int      i;
    size_t   k;
    int      rc = EXIT_OK;
    size_t   faults_cap = 0;

    memset(&o, 0, sizeof(o));
    memset(&t, 0, sizeof(t));
    memset(&inputs, 0, sizeof(inputs));
    memset(&files, 0, sizeof(files));
    o.seed = 1;
    o.replays = 4; /* RUNNING.md §9 SHOULDs a default above 1 */
    o.randomize = 1;
    o.mem_fill = 32;
    o.backend = &ppc_backend_sail;

    for (i = 1; i < argc; i++) {
        const char *a = argv[i];
        int         needs_value = 0;
        const char *value = NULL;

        if (strcmp(a, "--help") == 0 || strcmp(a, "-h") == 0) {
            usage(stdout);
            goto cleanup;
        }
        if (strcmp(a, "--version") == 0) {
            printf("ppc-runner " RUNNER_VERSION " (vector format %d.%d)\n",
                   PPC_FORMAT_MAJOR, PPC_FORMAT_MINOR);
            goto cleanup;
        }
        if (strcmp(a, "--verbose") == 0 || strcmp(a, "-v") == 0) {
            o.verbose = 1;
            continue;
        }
        if (strcmp(a, "--dry-run") == 0) {
            o.backend = &ppc_backend_dryrun;
            continue;
        }
        if (strcmp(a, "--json-report") == 0) {
            o.json_report = 1;
            continue;
        }
        if (strcmp(a, "--no-randomize") == 0) {
            o.randomize = 0;
            continue;
        }
        if (strcmp(a, "--fail-fast") == 0) {
            o.fail_fast = 1;
            continue;
        }
        if (strcmp(a, "--skip-timing") == 0) {
            o.skip_timing = 1;
            continue;
        }
        if (strcmp(a, "--strict") == 0) {
            o.strict = 1;
            continue;
        }
        if (strcmp(a, "--seed") == 0 || strcmp(a, "--replays") == 0 ||
            strcmp(a, "--filter") == 0 || strcmp(a, "--backend") == 0 ||
            strcmp(a, "--harness") == 0 || strcmp(a, "--mem-fill") == 0 ||
            strcmp(a, "--fault") == 0) {
            needs_value = 1;
            if (i + 1 >= argc) {
                fprintf(stderr, "ppc-runner: %s needs a value\n", a);
                rc = EXIT_USAGE;
                goto cleanup;
            }
            value = argv[++i];
        }
        if (needs_value) {
            if (strcmp(a, "--seed") == 0) {
                if (parse_u64(value, &o.seed) != 0) {
                    fprintf(stderr, "ppc-runner: bad --seed \"%s\"\n", value);
                    rc = EXIT_USAGE;
                    goto cleanup;
                }
            } else if (strcmp(a, "--replays") == 0) {
                uint64_t n;
                if (parse_u64(value, &n) != 0 || n == 0 || n > 1000000) {
                    fprintf(stderr, "ppc-runner: bad --replays \"%s\"\n", value);
                    rc = EXIT_USAGE;
                    goto cleanup;
                }
                o.replays = (unsigned)n;
            } else if (strcmp(a, "--mem-fill") == 0) {
                uint64_t n;
                if (strcmp(value, "all") == 0) {
                    o.mem_fill = PPC_MEM_FILL_ALL;
                } else if (parse_u64(value, &n) != 0 || n > PPC_PAGE_SIZE) {
                    fprintf(stderr, "ppc-runner: bad --mem-fill \"%s\" "
                                    "(0..%u, or \"all\")\n",
                            value, (unsigned)PPC_PAGE_SIZE);
                    rc = EXIT_USAGE;
                    goto cleanup;
                } else {
                    o.mem_fill = (unsigned)n;
                }
            } else if (strcmp(a, "--filter") == 0) {
                o.filter = value;
            } else if (strcmp(a, "--harness") == 0) {
                ppc_backend_sail_set_path(value);
            } else if (strcmp(a, "--fault") == 0) {
                if (o.nfaults == faults_cap) {
                    faults_cap = faults_cap ? faults_cap * 2 : 4;
                    o.faults = xrealloc(o.faults,
                                        faults_cap * sizeof(*o.faults));
                }
                if (parse_fault(value, &o.faults[o.nfaults], err,
                                sizeof(err)) != 0) {
                    fprintf(stderr, "ppc-runner: %s\n", err);
                    rc = EXIT_USAGE;
                    goto cleanup;
                }
                o.nfaults++;
            } else { /* --backend */
                if (strcmp(value, "dry-run") == 0) {
                    o.backend = &ppc_backend_dryrun;
                } else if (strcmp(value, "sail") == 0) {
                    o.backend = &ppc_backend_sail;
                } else if (strcmp(value, "custom") == 0) {
                    o.backend = &ppc_backend_custom;
                } else {
                    fprintf(stderr, "ppc-runner: unknown backend \"%s\" "
                                    "(dry-run, sail, custom)\n", value);
                    rc = EXIT_USAGE;
                    goto cleanup;
                }
            }
            continue;
        }
        if (a[0] == '-' && a[1] != '\0') {
            fprintf(stderr, "ppc-runner: unknown option \"%s\"\n", a);
            rc = EXIT_USAGE;
            goto cleanup;
        }
        pathlist_add(&inputs, a);
    }

    if (inputs.n == 0) {
        usage(stderr);
        rc = EXIT_USAGE;
        goto cleanup;
    }

    for (k = 0; k < inputs.n; k++) {
        if (collect(inputs.v[k], &files, err, sizeof(err)) != 0) {
            fprintf(stderr, "ppc-runner: %s\n", err);
            rc = EXIT_ERROR;
            goto cleanup;
        }
    }
    if (files.n == 0) {
        fprintf(stderr, "ppc-runner: no .json or .json.gz vector files found\n");
        rc = EXIT_ERROR;
        goto cleanup;
    }

    if (o.backend->open != NULL &&
        o.backend->open(o.backend, err, sizeof(err)) != 0) {
        fprintf(stderr, "ppc-runner: backend '%s': %s\n", o.backend->name, err);
        rc = EXIT_ERROR;
        goto cleanup;
    }

    for (k = 0; k < files.n; k++) {
        if (run_file(&o, files.v[k], &t) != 0) {
            break;
        }
    }

    if (o.backend->close != NULL) {
        o.backend->close(o.backend);
    }
    report_totals(&o, &t);

    if (t.errors > 0) {
        rc = EXIT_ERROR;
    } else if (t.failed > 0 || t.unsupported > 0) {
        rc = EXIT_FAILURES;
    }

cleanup:
    for (k = 0; k < inputs.n; k++) {
        free(inputs.v[k]);
    }
    free(inputs.v);
    for (k = 0; k < files.n; k++) {
        free(files.v[k]);
    }
    free(files.v);
    for (k = 0; k < o.nfaults; k++) {
        free(o.faults[k].bytes);
    }
    free(o.faults);
    ppc_backend_sail_set_path(NULL);
    return rc;
}
