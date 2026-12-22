/* SPDX-License-Identifier: GPL-3.0-or-later
 *
 * The printer of the simulator: the other end of the LPW-1 wire.
 *
 * The rules it follows are the ones `docs/PROTOCOL.md` states and the ones
 * `firmware/src/lpw1.c` implements; where the document leaves a rule open,
 * the reading is written down in the section "What this host reads where the
 * protocol leaves a rule open" of `firmware/README.md`.
 */
#ifndef SIM_H
#define SIM_H

#include <stdint.h>
#include <stdio.h>

#include "lpw1.h"

/* The tree of the capabilities document (json.h). */
struct json_value;

/* The four planes of the protocol, and as many trays as a printer may have. */
#define SIM_MAX_PLANES 4
#define SIM_MAX_TRAYS 16

/* One colour plane of one side of one page: the rows it holds. */
typedef struct {
  char     name[8]; /* "K", "C", "M", "Y" */
  uint8_t *bytes;   /* the rows, from row 0 of the side */
  size_t   len;     /* the bytes held */
  size_t   cap;     /* the room of the buffer */
} sim_plane_t;

/* One swath that was received: where it was and what it held. */
typedef struct {
  uint32_t row;
  uint32_t rows;
  char     digest[65]; /* the SHA-256 of the data of the swath, in hex */
} sim_swath_t;

/* One side of one page: what the printer was told, and what it received. */
typedef struct {
  uint32_t    page_no;
  uint8_t     side;
  uint8_t     plane_set;
  uint8_t     plane_count;
  uint8_t     tray;
  uint16_t    width_px;
  uint16_t    height_px;
  uint32_t    row_bytes;
  uint32_t    first_row; /* the first row that was received */
  uint32_t    rows_done; /* the row after the last one that was received */
  int         have_rows;
  int         interleaved; /* the planes of a swath are interleaved row by row */
  sim_plane_t planes[SIM_MAX_PLANES];
  sim_swath_t *swaths;   /* the swaths that were received, in order */
  size_t      swath_count;
  size_t      swath_cap;
} sim_page_t;

/* The printer itself. */
typedef struct {
  /* the capabilities document, as it was given, and what was read out of it */
  uint8_t *doc;
  size_t   doc_len;
  struct json_value *capabilities;
  int      have_capabilities;
  uint32_t page_width_px;
  uint32_t page_height_px;
  int      duplex;
  int      planes_interleaved;
  uint8_t  trays[SIM_MAX_TRAYS];
  size_t   tray_count;
  char     planes[SIM_MAX_PLANES][8];
  size_t   plane_count;

  /* the job the printer holds */
  int      job_open;
  uint32_t job_id;
  uint32_t outstanding; /* the swaths that were not acknowledged yet */
  int      failed;      /* the job cannot be printed */
  uint16_t error_code;  /* the code of the last error */
  uint8_t  tray;        /* the tray of the page being printed */

  /* the pages of the job */
  sim_page_t *pages;
  size_t      page_count;
  size_t      page_cap;
  sim_page_t *current;

  /* where the answers go, and where the pages are written */
  FILE       *out;
  const char *out_dir;
} sim_t;

void sim_init(sim_t *sim, FILE *out, const char *out_dir);
void sim_free(sim_t *sim);

/* Take the capabilities document and read out of it what the printer needs. */
void sim_set_capabilities(sim_t *sim, const uint8_t *doc, size_t len);

/* What to do with a frame the host sent. */
void sim_handle_frame(sim_t *sim, const lp_frame_t *frame);

/* What to do with a frame the stream reader refused. */
void sim_report(sim_t *sim, lp_status_t status, uint64_t offset);

/* What to do when the stream ends in the middle of a frame. */
void sim_truncated(sim_t *sim);

#endif /* SIM_H */
