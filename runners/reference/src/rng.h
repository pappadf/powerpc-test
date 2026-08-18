/* rng.h — xoshiro256** and splitmix64.
 *
 * Self-contained and deterministic: the same seed must produce the same
 * randomized envelope on every platform and every run, because a failure
 * report is only useful if `--seed` reproduces it (RUNNING.md §2 requires the
 * seed be logged).  libc's rand() is neither reproducible across platforms
 * nor of adequate quality, and is not used anywhere in this runner.
 *
 * Reference: Blackman & Vigna, "Scrambled linear pseudorandom number
 * generators" (xoshiro256**), public domain.
 */
#ifndef PPCTEST_RNG_H
#define PPCTEST_RNG_H

#include <stdint.h>

typedef struct {
    uint64_t s[4];
} ppc_rng;

/* Seeds the generator by expanding `seed` with splitmix64.  Any seed value,
 * including 0, is acceptable. */
void     ppc_rng_seed(ppc_rng *r, uint64_t seed);
uint64_t ppc_rng_next(ppc_rng *r);

/* Uniform in [0, bound); bound == 0 returns 0. */
uint64_t ppc_rng_below(ppc_rng *r, uint64_t bound);

/* A stateless mixing function used to derive per-vector seeds from
 * (master seed, file, vector index, replay index) so that a given vector's
 * randomization does not depend on how many vectors ran before it. */
uint64_t ppc_splitmix64(uint64_t x);

/* FNV-1a over a NUL-terminated string, for deriving seeds from file names. */
uint64_t ppc_hash_str(const char *s);

#endif /* PPCTEST_RNG_H */
