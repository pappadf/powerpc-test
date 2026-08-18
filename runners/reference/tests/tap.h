/* tap.h — the tiniest possible test harness: a counter and two macros. */
#ifndef PPCTEST_TAP_H
#define PPCTEST_TAP_H

#include <stdio.h>
#include <string.h>

static int tap_checks = 0;
static int tap_failed = 0;

#define CHECK(cond)                                                          \
    do {                                                                     \
        tap_checks++;                                                        \
        if (!(cond)) {                                                       \
            tap_failed++;                                                    \
            printf("  not ok: %s:%d: %s\n", __FILE__, __LINE__, #cond);      \
        }                                                                    \
    } while (0)

#define CHECK_STR(got, want)                                                 \
    do {                                                                     \
        const char *g_ = (got);                                              \
        const char *w_ = (want);                                             \
        tap_checks++;                                                        \
        if (g_ == NULL || strcmp(g_, w_) != 0) {                             \
            tap_failed++;                                                    \
            printf("  not ok: %s:%d: expected \"%s\", got \"%s\"\n",         \
                   __FILE__, __LINE__, w_, g_ ? g_ : "(null)");              \
        }                                                                    \
    } while (0)

#define TAP_DONE()                                                           \
    do {                                                                     \
        printf("  %d checks, %d failed\n", tap_checks, tap_failed);          \
        return tap_failed ? 1 : 0;                                           \
    } while (0)

#endif /* PPCTEST_TAP_H */
