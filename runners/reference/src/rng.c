#include "rng.h"

#include <stddef.h>

uint64_t ppc_splitmix64(uint64_t x)
{
    uint64_t z = x + 0x9E3779B97F4A7C15ULL;
    z = (z ^ (z >> 30)) * 0xBF58476D1CE4E5B9ULL;
    z = (z ^ (z >> 27)) * 0x94D049BB133111EBULL;
    return z ^ (z >> 31);
}

void ppc_rng_seed(ppc_rng *r, uint64_t seed)
{
    uint64_t x = seed;
    int      i;
    for (i = 0; i < 4; i++) {
        x = x + 0x9E3779B97F4A7C15ULL;
        r->s[i] = ppc_splitmix64(x - 0x9E3779B97F4A7C15ULL);
        r->s[i] = ppc_splitmix64(r->s[i] ^ (uint64_t)i);
    }
    /* An all-zero state is a fixed point of xoshiro; splitmix64 makes it
     * essentially impossible, but the guard costs nothing. */
    if ((r->s[0] | r->s[1] | r->s[2] | r->s[3]) == 0) {
        r->s[0] = 0x853C49E6748FEA9BULL;
    }
}

static uint64_t rotl(uint64_t x, int k)
{
    return (x << k) | (x >> (64 - k));
}

uint64_t ppc_rng_next(ppc_rng *r)
{
    uint64_t result = rotl(r->s[1] * 5, 7) * 9;
    uint64_t t = r->s[1] << 17;

    r->s[2] ^= r->s[0];
    r->s[3] ^= r->s[1];
    r->s[1] ^= r->s[2];
    r->s[0] ^= r->s[3];
    r->s[2] ^= t;
    r->s[3] = rotl(r->s[3], 45);

    return result;
}

uint64_t ppc_rng_below(ppc_rng *r, uint64_t bound)
{
    uint64_t limit, v;
    if (bound == 0) {
        return 0;
    }
    /* Rejection sampling: unbiased, and deterministic given the stream. */
    limit = (~(uint64_t)0) - ((~(uint64_t)0) % bound) - 1;
    do {
        v = ppc_rng_next(r);
    } while (v > limit);
    return v % bound;
}

uint64_t ppc_hash_str(const char *s)
{
    uint64_t h = 1469598103934665603ULL;
    if (s == NULL) {
        return h;
    }
    while (*s != '\0') {
        h ^= (uint64_t)(unsigned char)*s++;
        h *= 1099511628211ULL;
    }
    return h;
}
