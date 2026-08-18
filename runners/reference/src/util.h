/* util.h — allocation, hex encoding/decoding, small string helpers.
 *
 * powerpc-test reference runner.  Portable C99; libc only.
 */
#ifndef PPCTEST_UTIL_H
#define PPCTEST_UTIL_H

#include <stddef.h>
#include <stdint.h>

/* Allocation wrappers.  These abort the process on out-of-memory: the runner
 * is a batch tool with no meaningful recovery path, and failing loudly beats
 * threading an allocation error through every parser return. */
void *xmalloc(size_t n);
void *xcalloc(size_t count, size_t size);
void *xrealloc(void *p, size_t n);
char *xstrdup(const char *s);
char *xstrndup(const char *s, size_t n);

/* Number of hex digits used to print a value of `bits` bits, per
 * DECISIONS.md §3.1 ("zero-padded to the element's full width"): one digit
 * per four bits, rounded up.  A 1-bit field prints as "0x1", a 5-bit field
 * as "0x0F", a 32-bit register as "0x0000000C". */
size_t hex_digits_for_bits(unsigned bits);

/* Format `v` as an 0x-prefixed, zero-padded hex string for a `bits`-wide
 * element.  `buf` must hold at least 19 bytes (0x + 16 digits + NUL). */
void hex_format(char *buf, size_t bufsz, uint64_t v, unsigned bits);

/* Parse an 0x-prefixed hex scalar of at most `bits` bits.  Underscores are
 * tolerated on input (DECISIONS.md §3.1: "readers should tolerate them") but
 * never emitted.  Returns 0 on success, -1 on malformed input or overflow. */
int hex_parse_uint(const char *s, unsigned bits, uint64_t *out);

/* Parse a bare (no 0x) even-length hex byte string, as used by mem entries.
 * On success stores a malloc'd buffer and its length.  Returns 0 / -1.
 * An empty string is accepted and yields a NULL buffer of length 0. */
int hex_parse_bytes(const char *s, unsigned char **out, size_t *outlen);

/* Format `n` bytes as lowercase-free (uppercase) bare hex into a malloc'd
 * NUL-terminated string. */
char *hex_format_bytes(const unsigned char *b, size_t n);

#endif /* PPCTEST_UTIL_H */
