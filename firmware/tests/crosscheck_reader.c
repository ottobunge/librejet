/* SPDX-License-Identifier: GPL-3.0-or-later
 *
 * The reader the cross-check uses: it prints what the C library makes of the
 * bytes of a file, so that a program can compare it with the reference codec.
 *
 *     crosscheck_reader [--stream] [--chunk N] [--direction any|host|printer] <file>
 *
 * Without --stream the file holds frames one after the other and they are
 * read one by one.  With --stream the file holds records of a 32 bit length
 * and the bytes of a stream, and the streaming parser reads each of them.
 *
 * Every frame is printed as
 *
 *     FRAME offset=<n> type=<n> flags=<n> length=<n> fields=<name=value ...> payload=<hex>
 *
 * and every piece of damage as
 *
 *     DAMAGE offset=<n> status=<name>
 */
#include "lpw1.h"

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define STREAM_BUFFER (1u << 16)

static void print_payload(const uint8_t *payload, uint32_t length)
{
  uint32_t i;

  for (i = 0; i < length; i++) {
    printf("%02x", payload[i]);
  }
}

static void print_frame(uint64_t offset, const lp_frame_t *frame)
{
  lp_field_t fields[32];
  int count = lp_body_fields(frame->type, frame->payload, frame->length, fields, 32);
  int i;

  printf("FRAME offset=%llu type=%u flags=%u length=%u fields=",
         (unsigned long long)offset, frame->type, frame->flags, frame->length);
  for (i = 0; i < count; i++) {
    printf("%s%s=%llu", (i > 0) ? " " : "", fields[i].name, (unsigned long long)fields[i].value);
  }
  printf(" payload=");
  print_payload(frame->payload, frame->length);
  printf("\n");
}

static void on_frame(void *user, const lp_frame_t *frame, uint64_t offset)
{
  (void)user;
  print_frame(offset, frame);
}

static void on_error(void *user, lp_status_t status, uint64_t offset)
{
  (void)user;
  printf("DAMAGE offset=%llu status=%s\n", (unsigned long long)offset, lp_status_name(status));
}

/* Read the frames of a buffer one by one, as the reference decoder does. */
static int read_frames(const uint8_t *bytes, size_t len)
{
  size_t pos = 0;

  while (pos < len) {
    lp_frame_t frame;
    size_t used = 0;
    lp_status_t status = lp_frame_decode(bytes + pos, len - pos, LP_DIR_ANY, &frame, &used);

    if (status != LP_OK) {
      printf("DAMAGE offset=%lu status=%s\n", (unsigned long)pos, lp_status_name(status));
      return 1;
    }
    print_frame((uint64_t)pos, &frame);
    pos += used;
  }
  return 0;
}

/* Read a stream with the streaming parser, in chunks of `chunk` bytes. */
static int read_stream(const uint8_t *bytes, size_t len, size_t chunk, lp_direction_t dir)
{
  static uint8_t buffer[STREAM_BUFFER];
  lp_stream_t parser;
  size_t fed = 0;

  if (chunk == 0u) {
    chunk = len; /* the whole stream in one feed */
  }
  lp_stream_init(&parser, buffer, sizeof buffer, dir);
  parser.on_frame = on_frame;
  parser.on_error = on_error;
  while (fed < len) {
    size_t take = (len - fed < chunk) ? len - fed : chunk;
    size_t consumed = 0;
    lp_status_t status = lp_stream_feed(&parser, bytes + fed, take, &consumed);

    if (status != LP_OK) {
      printf("DAMAGE offset=%lu status=%s\n", (unsigned long)fed, lp_status_name(status));
      return 1;
    }
    if (consumed == 0u && take > 0u) {
      /* the buffer is full and the parser waits for room: it cannot happen
         with the buffer of this reader and the frames of the cross-check */
      printf("DAMAGE offset=%lu status=buffer too small\n", (unsigned long)fed);
      return 1;
    }
    fed += consumed;
  }
  return 0;
}

static uint32_t read_u32(const uint8_t *p)
{
  return (uint32_t)p[0] | ((uint32_t)p[1] << 8) | ((uint32_t)p[2] << 16) | ((uint32_t)p[3] << 24);
}

int main(int argc, char **argv)
{
  static uint8_t bytes[1u << 22];
  const char *path = NULL;
  int use_stream = 0;
  size_t chunk = 0; /* the whole stream in one feed */
  lp_direction_t dir = LP_DIR_ANY;
  FILE *file;
  size_t len;
  int i;

  for (i = 1; i < argc; i++) {
    if (strcmp(argv[i], "--stream") == 0) {
      use_stream = 1;
    } else if (strcmp(argv[i], "--chunk") == 0 && i + 1 < argc) {
      chunk = (size_t)strtoul(argv[++i], NULL, 10);
      if (chunk == 0u) {
        chunk = 1u;
      }
    } else if (strcmp(argv[i], "--direction") == 0 && i + 1 < argc) {
      const char *name = argv[++i];
      if (strcmp(name, "host") == 0) {
        dir = LP_DIR_HOST_TO_PRINTER;
      } else if (strcmp(name, "printer") == 0) {
        dir = LP_DIR_PRINTER_TO_HOST;
      } else {
        dir = LP_DIR_ANY;
      }
    } else {
      path = argv[i];
    }
  }
  if (path == NULL) {
    fprintf(stderr, "usage: %s [--stream] [--chunk N] [--direction any|host|printer] <file>\n",
            argv[0]);
    return 2;
  }

  file = fopen(path, "rb");
  if (file == NULL) {
    fprintf(stderr, "%s: cannot open\n", path);
    return 2;
  }
  len = fread(bytes, 1, sizeof bytes, file);
  fclose(file);

  if (!use_stream) {
    return read_frames(bytes, len);
  }

  /* the file holds records of a 32 bit length and the bytes of a stream */
  {
    size_t pos = 0;
    unsigned long index = 0;
    while (pos + 4u <= len) {
      uint32_t size = read_u32(bytes + pos);
      pos += 4u;
      if (size > len - pos) {
        fprintf(stderr, "the last record is cut off\n");
        return 2;
      }
      printf("STREAM %lu\n", index++);
      if (read_stream(bytes + pos, size, chunk, dir) != 0) {
        return 1;
      }
      pos += size;
    }
  }
  return 0;
}
