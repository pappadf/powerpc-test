/* step_sail.c — the example adaptation: drive the powerpc-sail single-step
 * harness over its line protocol (DECISIONS.md §4).
 *
 * This is both a worked example of adapting the runner to an out-of-process
 * emulator and CI's round-trip check (CI item 1): replaying the smoke tier
 * through the model that generated it must pass 100%.
 *
 * The harness is `powerpc-sail/build/ppc_p601_harness`, built upstream in
 * milestone M0.  If it is not there this backend fails at open() with a clear
 * message rather than at some confusing point mid-run.
 *
 * Protocol, verbatim from DECISIONS.md §4:
 *
 *   ->  RESET | SET <elem> <hex> | MEM <addr> <hexbytes> | OPCODE <hex>
 *       | STEP | QUIT
 *   <-  S <elem> <hex> ... | M <addr> <hexbytes> ... | FW/FMR/FMW/FF ...
 *       | EXC none|<hex> | HALT <hex> | DONE
 */
#if !defined(_WIN32)
#define _POSIX_C_SOURCE 200809L
#endif

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "../include/runner.h"
#include "util.h"

#define PPC_HARNESS_DEFAULT "powerpc-sail/build/ppc_p601_harness"

static char *harness_path = NULL;

void ppc_backend_sail_set_path(const char *path)
{
    free(harness_path);
    harness_path = (path != NULL) ? xstrdup(path) : NULL;
}

static const char *harness_path_effective(void)
{
    const char *p;
    if (harness_path != NULL) {
        return harness_path;
    }
    p = getenv("PPC_HARNESS");
    if (p != NULL && p[0] != '\0') {
        return p;
    }
    return PPC_HARNESS_DEFAULT;
}

#if defined(_WIN32)

/* No fork/exec here.  Rather than pull in a second process-spawning path that
 * cannot be tested, say so plainly. */
static int sail_open(ppc_backend *self, char *err, size_t errlen)
{
    (void)self;
    snprintf(err, errlen,
             "the 'sail' backend needs POSIX fork/exec, which this build does "
             "not have; run the harness yourself and use a custom backend");
    return -1;
}

static int sail_step(ppc_backend *self, const ppc_vector *vec,
                     const ppc_state *in, ppc_state *out,
                     char *err, size_t errlen)
{
    (void)self; (void)vec; (void)in; (void)out;
    snprintf(err, errlen, "sail backend unavailable on this platform");
    return -1;
}

static void sail_close(ppc_backend *self) { (void)self; }

const char *ppc_backend_sail_last_footprint(void) { return ""; }

#else /* POSIX */

#include <errno.h>
#include <signal.h>
#include <sys/types.h>
#include <sys/wait.h>
#include <unistd.h>

#define SAIL_MAX_LINE ((size_t)1 << 20)

typedef struct {
    pid_t  pid;
    FILE  *to;
    FILE  *from;
    char  *line;
    size_t linecap;
    /* Footprint of the most recent step, for --verbose. */
    unsigned long nfw, nfmr, nfmw, nff;
    char          exc[32];
    int           halted;
} sail_priv;

static sail_priv sail_state;

static int sail_open(ppc_backend *self, char *err, size_t errlen)
{
    const char *path = harness_path_effective();
    int         inpipe[2], outpipe[2];
    pid_t       pid;

    (void)self;
    if (access(path, X_OK) != 0) {
        snprintf(err, errlen,
                 "harness not found or not executable: %s\n"
                 "  build it upstream (powerpc-sail milestone M0), or point at "
                 "it with --harness <path> or PPC_HARNESS=<path>.\n"
                 "  Protocol: DECISIONS.md §4.",
                 path);
        return -1;
    }
    if (pipe(inpipe) != 0) {
        snprintf(err, errlen, "pipe: %s", strerror(errno));
        return -1;
    }
    if (pipe(outpipe) != 0) {
        snprintf(err, errlen, "pipe: %s", strerror(errno));
        close(inpipe[0]);
        close(inpipe[1]);
        return -1;
    }
    /* A harness that dies mid-run must give us an I/O error, not a signal. */
    signal(SIGPIPE, SIG_IGN);

    pid = fork();
    if (pid < 0) {
        snprintf(err, errlen, "fork: %s", strerror(errno));
        close(inpipe[0]);
        close(inpipe[1]);
        close(outpipe[0]);
        close(outpipe[1]);
        return -1;
    }
    if (pid == 0) {
        /* execv takes char *const[]; give it a mutable copy rather than
         * casting away const on a string we do not own. */
        char *prog = xstrdup(path);
        char *argv[2];
        dup2(inpipe[0], STDIN_FILENO);
        dup2(outpipe[1], STDOUT_FILENO);
        close(inpipe[0]);
        close(inpipe[1]);
        close(outpipe[0]);
        close(outpipe[1]);
        argv[0] = prog;
        argv[1] = NULL;
        execv(prog, argv);
        _exit(127);
    }
    close(inpipe[0]);
    close(outpipe[1]);

    memset(&sail_state, 0, sizeof(sail_state));
    sail_state.pid = pid;
    sail_state.to = fdopen(inpipe[1], "w");
    sail_state.from = fdopen(outpipe[0], "r");
    if (sail_state.to == NULL || sail_state.from == NULL) {
        snprintf(err, errlen, "fdopen: %s", strerror(errno));
        return -1;
    }
    return 0;
}

static void sail_close(ppc_backend *self)
{
    int status;
    (void)self;
    if (sail_state.to != NULL) {
        fputs("QUIT\n", sail_state.to);
        fflush(sail_state.to);
        fclose(sail_state.to);
        sail_state.to = NULL;
    }
    if (sail_state.from != NULL) {
        fclose(sail_state.from);
        sail_state.from = NULL;
    }
    if (sail_state.pid > 0) {
        waitpid(sail_state.pid, &status, 0);
        sail_state.pid = 0;
    }
    free(sail_state.line);
    sail_state.line = NULL;
    sail_state.linecap = 0;
}

const char *ppc_backend_sail_last_footprint(void)
{
    static char buf[96];
    snprintf(buf, sizeof(buf), "FW=%lu FMR=%lu FMW=%lu FF=%lu EXC=%s%s",
             sail_state.nfw, sail_state.nfmr, sail_state.nfmw, sail_state.nff,
             sail_state.exc, sail_state.halted ? " HALT" : "");
    return buf;
}

/* Reads one line, without its newline.  NULL on EOF or over-long line. */
static char *sail_readline(sail_priv *p)
{
    size_t len = 0;

    if (p->line == NULL) {
        p->linecap = 256;
        p->line = xmalloc(p->linecap);
    }
    for (;;) {
        int ch = fgetc(p->from);
        if (ch == EOF) {
            if (len == 0) {
                return NULL;
            }
            break;
        }
        if (ch == '\n') {
            break;
        }
        if (len + 1 >= p->linecap) {
            if (p->linecap >= SAIL_MAX_LINE) {
                return NULL;
            }
            p->linecap *= 2;
            p->line = xrealloc(p->line, p->linecap);
        }
        p->line[len++] = (char)ch;
    }
    p->line[len] = '\0';
    if (len > 0 && p->line[len - 1] == '\r') {
        p->line[len - 1] = '\0';
    }
    return p->line;
}

/* Send every nonzero run of a page as one MEM line.  Runs separated by fewer
 * than this many zero bytes are merged: fewer, longer lines are cheaper than
 * many short ones. */
#define MEM_RUN_GAP 16

static void send_page(FILE *to, const ppc_page *pg)
{
    unsigned i = 0;
    while (i < PPC_PAGE_SIZE) {
        unsigned start, end, j;
        while (i < PPC_PAGE_SIZE && pg->b[i] == 0) {
            i++;
        }
        if (i >= PPC_PAGE_SIZE) {
            return;
        }
        start = i;
        end = i;
        for (j = i; j < PPC_PAGE_SIZE; j++) {
            if (pg->b[j] != 0) {
                end = j + 1;
            } else if (j >= end + MEM_RUN_GAP) {
                break;
            }
        }
        fprintf(to, "MEM 0x%08lX ", (unsigned long)(pg->base + start));
        for (j = start; j < end; j++) {
            fprintf(to, "%02X", pg->b[j]);
        }
        fputc('\n', to);
        i = end;
    }
}

static int sail_step(ppc_backend *self, const ppc_vector *vec,
                     const ppc_state *in, ppc_state *out,
                     char *err, size_t errlen)
{
    sail_priv *p = &sail_state;
    int        id;
    uint32_t  *bases = NULL;
    size_t     npages, k;
    int        saw_done = 0;

    (void)self;
    (void)vec;

    if (p->to == NULL || p->from == NULL) {
        snprintf(err, errlen, "sail backend not open");
        return -1;
    }

    p->nfw = p->nfmr = p->nfmw = p->nff = 0;
    p->halted = 0;
    strcpy(p->exc, "none");

    fputs("RESET\n", p->to);
    for (id = 0; id < PPC_NELEM; id++) {
        char hex[24];
        /* Only what THIS core has: the harness answers ERR for an element it
         * does not know, which would lose the whole step. */
        if (!ppc_elem_active(id)) {
            continue;
        }
        hex_format(hex, sizeof(hex), in->e[id], ppc_elems[id].bits);
        fprintf(p->to, "SET %s %s\n", ppc_elems[id].name, hex);
    }
    npages = ppc_mem_page_union(&in->mem, NULL, &bases);
    for (k = 0; k < npages; k++) {
        const ppc_page *pg = ppc_mem_find_page(&in->mem, bases[k]);
        if (pg != NULL) {
            send_page(p->to, pg);
        }
    }
    free(bases);
    /* Decision D1: the opcode lives at cia.  The MEM lines above already put
     * it there; issuing OPCODE as well is idempotent and exercises the
     * documented command. */
    fprintf(p->to, "OPCODE 0x%08lX\n", (unsigned long)vec->opcode);
    fputs("STEP\n", p->to);
    if (fflush(p->to) != 0) {
        snprintf(err, errlen, "harness closed its input (%s)", strerror(errno));
        return -1;
    }

    for (;;) {
        char *line = sail_readline(p);
        char *sp;
        if (line == NULL) {
            snprintf(err, errlen,
                     "harness produced no DONE (exited or line too long)");
            return -1;
        }
        if (line[0] == '\0' || line[0] == '#') {
            continue;
        }
        if (strcmp(line, "DONE") == 0) {
            saw_done = 1;
            break;
        }
        sp = strchr(line, ' ');
        if (sp == NULL) {
            snprintf(err, errlen, "unparsable harness response: \"%.120s\"",
                     line);
            return -1;
        }
        *sp++ = '\0';
        if (strcmp(line, "S") == 0) {
            char    *val = strchr(sp, ' ');
            uint64_t v;
            int      eid;
            if (val == NULL) {
                snprintf(err, errlen, "malformed S line");
                return -1;
            }
            *val++ = '\0';
            eid = ppc_elem_by_name(sp);
            if (eid < 0) {
                snprintf(err, errlen,
                         "harness reported unknown element \"%.60s\" "
                         "(not in DECISIONS.md §3.2)", sp);
                return -1;
            }
            if (hex_parse_uint(val, ppc_elems[eid].bits, &v) != 0) {
                snprintf(err, errlen, "harness sent bad value for %s: \"%.60s\"",
                         sp, val);
                return -1;
            }
            ppc_state_set(out, eid, v);
        } else if (strcmp(line, "M") == 0) {
            char          *bytes = strchr(sp, ' ');
            uint64_t       addr;
            unsigned char *buf = NULL;
            size_t         n = 0;
            if (bytes == NULL) {
                snprintf(err, errlen, "malformed M line");
                return -1;
            }
            *bytes++ = '\0';
            if (hex_parse_uint(sp, 32, &addr) != 0 ||
                hex_parse_bytes(bytes, &buf, &n) != 0 || n == 0) {
                free(buf);
                snprintf(err, errlen, "malformed M line payload");
                return -1;
            }
            ppc_mem_write(&out->mem, (uint32_t)addr, buf, n);
            free(buf);
        } else if (strcmp(line, "FW") == 0) {
            p->nfw++;
        } else if (strcmp(line, "FMR") == 0) {
            p->nfmr++;
        } else if (strcmp(line, "FMW") == 0) {
            p->nfmw++;
        } else if (strcmp(line, "FF") == 0) {
            p->nff++;
        } else if (strcmp(line, "EXC") == 0) {
            snprintf(p->exc, sizeof(p->exc), "%s", sp);
        } else if (strcmp(line, "HALT") == 0) {
            p->halted = 1;
        } else {
            snprintf(err, errlen, "unknown harness response \"%.60s\"", line);
            return -1;
        }
    }
    return saw_done ? 0 : -1;
}

#endif /* POSIX */

ppc_backend ppc_backend_sail = {
    "sail",
    "drive powerpc-sail's single-step harness (DECISIONS.md §4)",
    sail_open,
    sail_step,
    sail_close,
    NULL
};
