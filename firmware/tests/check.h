/* SPDX-License-Identifier: GPL-3.0-or-later
 *
 * A very small test harness.  The firmware tests must build wherever the
 * library builds, so they bring their own assertions instead of a framework.
 */
#ifndef LP_CHECK_H
#define LP_CHECK_H

#include <stdio.h>
#include <string.h>

static int lp_checks_failed = 0;

static void lp_check_failed(const char *file, int line, const char *expr)
{
  fprintf(stderr, "FAIL %s:%d: %s\n", file, line, expr);
  lp_checks_failed++;
}

#define CHECK(cond) \
  do { \
    if (!(cond)) { \
      lp_check_failed(__FILE__, __LINE__, #cond); \
    } \
  } while (0)

#define CHECK_INT(got, want) \
  do { \
    long long lp_got_ = (long long)(got); \
    long long lp_want_ = (long long)(want); \
    if (lp_got_ != lp_want_) { \
      fprintf(stderr, "FAIL %s:%d: %s is %lld, expected %lld\n", \
              __FILE__, __LINE__, #got, lp_got_, lp_want_); \
      lp_checks_failed++; \
    } \
  } while (0)

#define CHECK_MEM(got, want, len) \
  do { \
    size_t lp_len_ = (size_t)(len); \
    const void *lp_got_ = (const void *)(got); \
    const void *lp_want_ = (const void *)(want); \
    if (lp_len_ > 0u && (lp_got_ == NULL || lp_want_ == NULL)) { \
      fprintf(stderr, "FAIL %s:%d: %s compares %lu byte(s) with a null pointer\n", \
              __FILE__, __LINE__, #got, (unsigned long)lp_len_); \
      lp_checks_failed++; \
    } else if (lp_len_ > 0u && memcmp(lp_got_, lp_want_, lp_len_) != 0) { \
      fprintf(stderr, "FAIL %s:%d: %s differs\n", __FILE__, __LINE__, #got); \
      lp_checks_failed++; \
    } \
  } while (0)

#define CHECK_STR(got, want) \
  do { \
    const char *lp_got_ = (got); \
    const char *lp_want_ = (want); \
    if (strcmp(lp_got_, lp_want_) != 0) { \
      fprintf(stderr, "FAIL %s:%d: %s is \"%s\", expected \"%s\"\n", \
              __FILE__, __LINE__, #got, lp_got_, lp_want_); \
      lp_checks_failed++; \
    } \
  } while (0)

#define CHECK_STATUS(got, want) CHECK_INT((int)(got), (int)(want))

static int lp_test_report(const char *name)
{
  if (lp_checks_failed == 0) {
    printf("%s: all checks passed\n", name);
    return 0;
  }
  fprintf(stderr, "%s: %d check(s) failed\n", name, lp_checks_failed);
  return 1;
}

#endif /* LP_CHECK_H */
