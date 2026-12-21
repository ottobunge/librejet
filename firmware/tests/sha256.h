/* SPDX-License-Identifier: GPL-3.0-or-later
 *
 * SHA-256 (FIPS 180-4), for the tests only: the golden vectors describe the
 * raster of a swath by its digest, and the firmware itself has no use for
 * one.
 */
#ifndef LP_SHA256_H
#define LP_SHA256_H

#include <stddef.h>
#include <stdint.h>

/* The digest of `len` bytes, as 32 bytes. */
void lp_sha256(const uint8_t *data, size_t len, uint8_t out[32]);

/* The digest of `len` bytes, as 64 lower case hex digits and a zero. */
void lp_sha256_hex(const uint8_t *data, size_t len, char out[65]);

#endif /* LP_SHA256_H */
