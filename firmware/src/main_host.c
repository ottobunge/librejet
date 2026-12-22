/* SPDX-License-Identifier: GPL-3.0-or-later
 *
 * The host build of the firmware skeleton.
 *
 * It reads a hex vector (the format of the .hex files in protocol/golden)
 * and prints the frames it holds.  It is the smallest program that uses the
 * library from end to end, and the one to reach for when a vector does not
 * decode.
 *
 *     lpfw-host protocol/golden/job_k_simplex.hex
 *     lpfw-host --stream protocol/golden/job_k_simplex.hex
 */
#include "lpw1.h"

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define MAX_BYTES (1u << 20)

static int hex_digit(int c)
{
  if (c >= '0' && c <= '9') {
    return c - '0';
  }
  if (c >= 'a' && c <= 'f') {
    return c - 'a' + 10;
  }
  if (c >= 'A' && c <= 'F') {
    return c - 'A' + 10;
  }
  return -1;
}

static int is_hex_text(const char *text, size_t len)
{
  size_t i;

  for (i = 0; i < len; i++) {
    if (hex_digit((unsigned char)text[i]) < 0) {
      return 0;
    }
  }
  return 1;
}

/* Read the hex text of the .hex files in protocol/golden: an offset column,
 * then the bytes, sixteen to a line. */
static size_t read_hex(FILE *file, uint8_t *out, size_t cap)
{
  char line[1024];
  size_t len = 0;

  while (fgets(line, sizeof line, file) != NULL) {
    char *token = strtok(line, " \t\r\n");
    int first = 1;

    while (token != NULL) {
      size_t token_len = strlen(token);

      if (first && token_len == 8 && is_hex_text(token, token_len)) {
        token = strtok(NULL, " \t\r\n");
        first = 0;
        continue;
      }
      first = 0;
      if (token_len == 2 && is_hex_text(token, token_len)) {
        int hi = hex_digit((unsigned char)token[0]);
        int lo = hex_digit((unsigned char)token[1]);
        if (len < cap) {
          out[len] = (uint8_t)((hi << 4) | lo);
          len++;
        }
      }
      token = strtok(NULL, " \t\r\n");
    }
  }
  return len;
}

static void print_frame(const lp_frame_t *frame)
{
  lp_field_t fields[16];
  const char *name = lp_type_name(frame->type);
  int count = lp_body_fields(frame->type, frame->payload, frame->length, fields, 16);
  int i;

  printf("%-10s flags=0x%04x payload=%u", (name != NULL) ? name : "?", frame->flags, frame->length);
  for (i = 0; i < count; i++) {
    printf(" %s=%llu", fields[i].name, (unsigned long long)fields[i].value);
  }
  printf("\n");
}

static void print_stream_frame(void *user, const lp_frame_t *frame, uint64_t offset)
{
  (void)user;
  printf("at %llu ", (unsigned long long)offset);
  print_frame(frame);
}

static void print_stream_error(void *user, lp_status_t status, uint64_t offset)
{
  (void)user;
  printf("damage at %llu: %s\n", (unsigned long long)offset, lp_status_name(status));
}

/* Read the stream with the streaming parser and print every frame it holds. */
static void print_stream(const uint8_t *bytes, size_t len)
{
  static uint8_t buffer[MAX_BYTES];
  lp_stream_t parser;
  size_t fed = 0;

  lp_stream_init(&parser, buffer, sizeof buffer, LP_DIR_ANY);
  parser.on_frame = print_stream_frame;
  parser.on_error = print_stream_error;
  while (fed < len) {
    size_t consumed = 0;
    lp_status_t status = lp_stream_feed(&parser, bytes + fed, len - fed, &consumed);

    if (status != LP_OK) {
      printf("damage at %llu: %s\n", (unsigned long long)fed, lp_status_name(status));
      return;
    }
    if (consumed == 0u) {
      printf("the buffer of the reader is full at %lu\n", (unsigned long)fed);
      return;
    }
    fed += consumed;
  }
}

int main(int argc, char **argv)
{
  static uint8_t bytes[MAX_BYTES];
  const char *path;
  int use_stream = 0;
  FILE *file;
  size_t len;
  size_t pos = 0;

  if (argc == 3 && strcmp(argv[1], "--stream") == 0) {
    use_stream = 1;
    path = argv[2];
  } else if (argc == 2) {
    path = argv[1];
  } else {
    fprintf(stderr, "usage: %s [--stream] <vector.hex>\n", argv[0]);
    return 2;
  }

  file = fopen(path, "rb");
  if (file == NULL) {
    fprintf(stderr, "%s: cannot open\n", path);
    return 2;
  }
  len = read_hex(file, bytes, sizeof bytes);
  fclose(file);

  printf("%s: %lu byte(s)\n", path, (unsigned long)len);
  if (use_stream) {
    print_stream(bytes, len);
    return 0;
  }
  while (pos < len) {
    lp_frame_t frame;
    size_t used = 0;
    lp_status_t status = lp_frame_decode(bytes + pos, len - pos, LP_DIR_ANY, &frame, &used);

    if (status != LP_OK) {
      fprintf(stderr, "offset %lu: %s\n", (unsigned long)pos, lp_status_name(status));
      return 1;
    }
    print_frame(&frame);
    pos += used;
  }
  return 0;
}
