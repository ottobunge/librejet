/* SPDX-License-Identifier: GPL-3.0-or-later
 *
 * The firmware simulator: the printer's end of the wire.
 *
 * It reads the frames of a host on its standard input and writes the frames of
 * a printer on its standard output.  It is built from the protocol library of
 * the firmware (`src/lpw1.c`), so what it reads and what it writes are the
 * frames of LPW-1 and not a copy of them.
 *
 *     lpw1-sim --capabilities capabilities.json --out pages/
 *
 * The capabilities document is the one of a machine profile: the answer of the
 * printer to the probe of the host is that document, byte for byte.  On the
 * COMMIT of a job the simulator writes what it was given: one binary PBM (P4)
 * file per plane of every side of every page, and a JSON file with the digest
 * of what was printed.
 */
/* The program reads its input with read(2) and makes its directories with
 * mkdir(2): both are POSIX. */
#define _POSIX_C_SOURCE 200809L

#include <errno.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <sys/types.h>
#include <unistd.h>

#include "lpw1.h"
#include "sim.h"

/* The largest frame the protocol allows, header and checksum included: the
 * buffer of the stream reader must be able to hold it. */
#define SIM_BUFFER_SIZE ((size_t)LP_MAX_PAYLOAD + LP_FRAME_OVERHEAD)

static void sim_usage(FILE *stream, const char *program)
{
  fprintf(stream, "usage: %s --capabilities FILE [--out DIR]\n", program);
  fprintf(stream,
          "  --capabilities FILE  the capabilities document of the printer, as JSON\n"
          "  --out DIR            the directory the pages are written to\n");
}

/* Read a file whole.  Returns NULL when it cannot be read. */
static uint8_t *read_file(const char *path, size_t *len)
{
  FILE *file = fopen(path, "rb");
  uint8_t *data = NULL;
  size_t cap = 0;
  size_t used = 0;

  if (file == NULL) {
    return NULL;
  }
  for (;;) {
    size_t got;

    if (used + 65536u > cap) {
      size_t next = (cap == 0u) ? 131072u : cap * 2u;
      uint8_t *grown = realloc(data, next);

      if (grown == NULL) {
        free(data);
        fclose(file);
        return NULL;
      }
      data = grown;
      cap = next;
    }
    got = fread(data + used, 1, cap - used, file);
    used += got;
    if (got == 0u) {
      break;
    }
  }
  fclose(file);
  if (data == NULL) {
    data = malloc(1u);
    if (data == NULL) {
      return NULL;
    }
  }
  *len = used;
  return data;
}

/* Make a directory and the directories above it. */
static int make_directories(const char *path)
{
  char buffer[1024];
  size_t len = strlen(path);
  size_t i;

  if (len == 0u || len >= sizeof buffer) {
    return 0;
  }
  memcpy(buffer, path, len + 1u);
  for (i = 1u; i < len; i++) {
    if (buffer[i] == '/') {
      buffer[i] = '\0';
      if (mkdir(buffer, 0777) != 0 && errno != EEXIST) {
        return 0;
      }
      buffer[i] = '/';
    }
  }
  if (mkdir(buffer, 0777) != 0 && errno != EEXIST) {
    return 0;
  }
  return 1;
}

/* Does these bytes begin a frame?  A part of the magic may be the beginning
 * of one, so the bytes are compared as far as they go. */
static int looks_like_a_frame(const uint8_t *bytes, size_t len)
{
  static const uint8_t magic[4] = { 'L', 'P', 'W', '1' };

  if (len == 0u) {
    return 0;
  }
  if (len >= 4u) {
    return memcmp(bytes, magic, 4u) == 0;
  }
  return memcmp(bytes, magic, len) == 0;
}

static void on_frame(void *user, const lp_frame_t *frame, uint64_t offset)
{
  (void)offset;
  sim_handle_frame((sim_t *)user, frame);
}

static void on_error(void *user, lp_status_t status, uint64_t offset)
{
  sim_report((sim_t *)user, status, offset);
}

int main(int argc, char **argv)
{
  const char *capabilities_path = NULL;
  const char *out_dir = ".";
  const char *program = (argc > 0) ? argv[0] : "lpw1-sim";
  uint8_t *capabilities = NULL;
  size_t capabilities_len = 0;
  uint8_t *buffer;
  lp_stream_t parser;
  sim_t sim;
  uint8_t chunk[4096];
  int i;

  for (i = 1; i < argc; i++) {
    if (strcmp(argv[i], "--capabilities") == 0 && i + 1 < argc) {
      capabilities_path = argv[++i];
    } else if (strcmp(argv[i], "--out") == 0 && i + 1 < argc) {
      out_dir = argv[++i];
    } else if (strcmp(argv[i], "--help") == 0) {
      sim_usage(stdout, program);
      return 0;
    } else {
      fprintf(stderr, "lpw1-sim: unknown argument %s\n", argv[i]);
      sim_usage(stderr, program);
      return 2;
    }
  }
  if (capabilities_path == NULL) {
    fprintf(stderr, "lpw1-sim: --capabilities FILE is needed\n");
    sim_usage(stderr, program);
    return 2;
  }

  capabilities = read_file(capabilities_path, &capabilities_len);
  if (capabilities == NULL) {
    fprintf(stderr, "lpw1-sim: cannot read %s\n", capabilities_path);
    return 2;
  }

  buffer = malloc(SIM_BUFFER_SIZE);
  if (buffer == NULL) {
    fprintf(stderr, "lpw1-sim: out of memory\n");
    free(capabilities);
    return 1;
  }

  sim_init(&sim, stdout, out_dir);
  sim_set_capabilities(&sim, capabilities, capabilities_len);
  free(capabilities);

  if (!make_directories(out_dir)) {
    fprintf(stderr, "lpw1-sim: cannot make the directory %s\n", out_dir);
    sim_free(&sim);
    free(buffer);
    return 1;
  }

  lp_stream_init(&parser, buffer, SIM_BUFFER_SIZE, LP_DIR_HOST_TO_PRINTER);
  parser.on_frame = on_frame;
  parser.on_error = on_error;
  parser.user = &sim;

  /* The bytes are read with read(2) and not with fread(3): fread waits for
   * the whole buffer it was asked for, and the host sends a frame at a time.
   */
  for (;;) {
    ssize_t got = read(STDIN_FILENO, chunk, sizeof chunk);
    size_t offset = 0;

    if (got < 0) {
      if (errno == EINTR) {
        continue;
      }
      fprintf(stderr, "lpw1-sim: cannot read the standard input: %s\n", strerror(errno));
      sim_free(&sim);
      free(buffer);
      return 1;
    }
    if (got == 0) {
      break; /* the end of the stream */
    }
    while (offset < (size_t)got) {
      size_t consumed = 0;

      lp_stream_feed(&parser, chunk + offset, (size_t)got - offset, &consumed);
      if (consumed == 0u) {
        break; /* the buffer holds a frame that is not complete */
      }
      offset += consumed;
    }
  }

  /* The stream ended in the middle of a frame: the frame is truncated.  Bytes
   * that do not begin one are the end of damage the stream reader has already
   * reported, and are left alone (docs/DECISIONS.md, D5). */
  {
    size_t left = lp_stream_buffered(&parser);

    if (left > 0u && looks_like_a_frame(parser.buf + parser.pos, left)) {
      sim_truncated(&sim);
    }
  }

  sim_free(&sim);
  free(buffer);
  return 0;
}
