/* SPDX-License-Identifier: GPL-3.0-or-later
 *
 * The printer of the simulator: the other end of the LPW-1 wire.
 *
 * What it does is what `docs/PROTOCOL.md` states for a printer: it says what
 * it is with a HELLO frame, it acknowledges the swaths it receives, it
 * reports its progress and its state, it refuses the frames it must refuse
 * with an ERROR frame, it takes a CANCEL, and it closes a job with a COMMIT.
 * The bytes of the frames come from the protocol library of the firmware
 * (`src/lpw1.c`), so the simulator cannot drift away from it.
 *
 * The rules the document leaves open are listed in `firmware/README.md`.
 */
#include "sim.h"

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "json.h"
#include "sha256.h"

/* The window of the protocol: the swaths the host may have outstanding
 * before a DATA_ACK (docs/PROTOCOL.md, Flow control). */
#define SIM_WINDOW_SWATHS 16

/* The plane sets of the protocol: K only, and K C M Y (docs/PROTOCOL.md,
 * PAGE).  The order of the planes is the one of the protocol. */
static const char *const sim_plane_names[2][SIM_MAX_PLANES] = {
  { "K", NULL, NULL, NULL },
  { "K", "C", "M", "Y" }
};

static const uint8_t sim_plane_counts[2] = { 1, 4 };

/* ---- sending ---------------------------------------------------------------- */

static void sim_send(sim_t *sim, uint8_t type, const uint8_t *payload, uint32_t len)
{
  uint8_t *frame;
  size_t frame_len = 0;
  size_t need = LP_FRAME_OVERHEAD + (size_t)len;

  frame = malloc(need);
  if (frame == NULL) {
    return;
  }
  if (lp_frame_encode(type, 0, payload, len, frame, need, &frame_len) == LP_OK) {
    fwrite(frame, 1, frame_len, sim->out);
    fflush(sim->out);
  }
  free(frame);
}

static void sim_send_error(sim_t *sim, uint32_t job_id, uint16_t code, const char *message)
{
  lp_error_t error;
  uint8_t *payload;
  size_t len = 0;
  size_t need;

  error.job_id = job_id;
  error.code = code;
  error.message = (const uint8_t *)message;
  error.message_len = (uint32_t)strlen(message);
  need = LP_ERROR_HEADER_SIZE + (size_t)error.message_len;
  payload = malloc(need);
  if (payload == NULL) {
    return;
  }
  if (lp_error_encode(&error, payload, need, &len) == LP_OK) {
    sim_send(sim, LP_T_ERROR, payload, (uint32_t)len);
  }
  free(payload);
}

static void sim_send_state(sim_t *sim, uint8_t state, int committed)
{
  lp_state_t report;
  uint8_t payload[LP_STATE_PAYLOAD_SIZE];
  size_t pages = 0;
  size_t i;

  for (i = 0; i < sim->page_count; i++) {
    size_t j;
    int seen = 0;

    for (j = 0; j < i; j++) {
      if (sim->pages[j].page_no == sim->pages[i].page_no) {
        seen = 1;
      }
    }
    if (!seen) {
      pages++;
    }
  }

  memset(&report, 0, sizeof report);
  report.state = state;
  report.tray = sim->tray;
  report.media = 0;
  report.duplex = sim->duplex ? 1u : 0u;
  report.media_present = (state == LP_S_PRINTING) ? 1u : 0u;
  report.cover_open = 0;
  report.committed = committed ? 1u : 0u;
  report.reserved = 0;
  report.job_id = sim->job_id;
  report.pages_completed = committed ? (uint32_t)pages : 0u;
  report.error_code = sim->error_code;
  if (lp_state_encode(&report, payload) == LP_OK) {
    sim_send(sim, LP_T_STATE, payload, sizeof payload);
  }
}

static void sim_send_progress(sim_t *sim)
{
  lp_progress_t progress;
  uint8_t payload[LP_PROGRESS_PAYLOAD_SIZE];
  const sim_page_t *page = sim->current;

  memset(&progress, 0, sizeof progress);
  progress.job_id = sim->job_id;
  progress.page_no = (page != NULL) ? page->page_no : 0u;
  progress.side = (page != NULL) ? page->side : 0u;
  progress.rows_done = (page != NULL && page->have_rows) ? page->rows_done - page->first_row : 0u;
  progress.rows_total = (page != NULL) ? page->height_px : 0u;
  if (lp_progress_encode(&progress, payload) == LP_OK) {
    sim_send(sim, LP_T_PROGRESS, payload, sizeof payload);
  }
}

static void sim_send_data_ack(sim_t *sim)
{
  lp_job_t job;
  uint8_t payload[LP_JOB_PAYLOAD_SIZE];

  job.job_id = sim->job_id;
  if (lp_job_encode(&job, payload) == LP_OK) {
    sim_send(sim, LP_T_DATA_ACK, payload, sizeof payload);
  }
}

/* ---- the capabilities -------------------------------------------------------- */

/* The planes of a plane set, in the order of the protocol. */
static const char *const *sim_planes_of(uint8_t plane_set)
{
  if (plane_set >= 2u) {
    return NULL;
  }
  return sim_plane_names[plane_set];
}

static uint8_t sim_plane_count_of(uint8_t plane_set)
{
  if (plane_set >= 2u) {
    return 0;
  }
  return sim_plane_counts[plane_set];
}

/* Does the printer have a colour set that holds every plane of the set? */
static int sim_has_colour_set(sim_t *sim, uint8_t plane_set)
{
  const char *const *planes = sim_planes_of(plane_set);
  const json_value_t *colors;
  size_t i;
  int p;

  if (planes == NULL || !sim->have_capabilities) {
    return 1;
  }
  colors = json_member(sim->capabilities, "colors");
  if (!json_is_array(colors)) {
    return 1;
  }
  for (i = 0; i < colors->item_count; i++) {
    const json_value_t *entry = colors->items[i];
    int holds = 1;

    if (!json_is_array(entry)) {
      continue;
    }
    for (p = 0; p < sim_plane_count_of(plane_set); p++) {
      size_t j;
      int found = 0;

      for (j = 0; j < entry->item_count; j++) {
        const char *name = json_string(entry->items[j]);

        if (name != NULL && strcmp(name, planes[p]) == 0) {
          found = 1;
        }
      }
      if (!found) {
        holds = 0;
      }
    }
    if (holds) {
      return 1;
    }
  }
  return 0;
}

/* Is every plane of the set installed? */
static int sim_has_planes(sim_t *sim, uint8_t plane_set)
{
  const char *const *planes = sim_planes_of(plane_set);
  int p;

  if (planes == NULL || !sim->have_capabilities) {
    return 1;
  }
  for (p = 0; p < sim_plane_count_of(plane_set); p++) {
    size_t i;
    int found = 0;

    for (i = 0; i < sim->plane_count; i++) {
      if (strcmp(sim->planes[i], planes[p]) == 0) {
        found = 1;
      }
    }
    if (!found) {
      return 0;
    }
  }
  return 1;
}

static int sim_has_tray(sim_t *sim, uint8_t tray)
{
  size_t i;

  if (tray == 0u) {
    return 1; /* 0 is the printer's default tray */
  }
  if (!sim->have_capabilities || sim->tray_count == 0u) {
    return 1; /* the document does not say which trays there are */
  }
  for (i = 0; i < sim->tray_count; i++) {
    if (sim->trays[i] == tray) {
      return 1;
    }
  }
  return 0;
}

/* Read the capabilities document.  The document is used as it is: the answer
 * to the probe is the file itself, byte for byte. */
static void sim_read_capabilities(sim_t *sim)
{
  json_value_t *root;
  char error[128];
  const json_value_t *value;

  root = json_parse((const char *)sim->doc, sim->doc_len, error, sizeof error);
  if (root == NULL) {
    fprintf(stderr, "lpw1-sim: the capabilities document is not JSON: %s\n", error);
    return;
  }
  if (!json_is_object(root)) {
    fprintf(stderr, "lpw1-sim: the capabilities document is not a JSON object\n");
    json_free(root);
    return;
  }
  sim->capabilities = root;
  sim->have_capabilities = 1;

  value = json_member(root, "protocol");
  if (json_is_number(value) && (int)json_number(value) != (int)LP_VERSION) {
    fprintf(stderr, "lpw1-sim: the capabilities document announces protocol %d, this "
                    "printer speaks %d\n",
            (int)json_number(value), (int)LP_VERSION);
  }

  value = json_member(root, "page");
  if (json_is_object(value)) {
    const json_value_t *width = json_member(value, "width_px");
    const json_value_t *height = json_member(value, "height_px");

    if (json_is_number(width)) {
      sim->page_width_px = (uint32_t)json_number(width);
    }
    if (json_is_number(height)) {
      sim->page_height_px = (uint32_t)json_number(height);
    }
  }

  value = json_member(root, "duplex");
  /* The printer can print the back side when the document says so with an
   * object (docs/PROTOCOL.md, PAGE: `duplex` is false or an object). */
  sim->duplex = json_is_object(value) ? 1 : 0;

  value = json_member(root, "planes_interleaved");
  sim->planes_interleaved = json_is_bool(value) ? json_bool(value) : 1;

  value = json_member(root, "planes");
  if (json_is_array(value)) {
    size_t i;

    for (i = 0; i < value->item_count && sim->plane_count < SIM_MAX_PLANES; i++) {
      const char *name = json_string(value->items[i]);

      if (name != NULL) {
        snprintf(sim->planes[sim->plane_count], sizeof sim->planes[0], "%s", name);
        sim->plane_count++;
      }
    }
  }

  value = json_member(root, "trays");
  if (json_is_array(value)) {
    size_t i;

    for (i = 0; i < value->item_count && sim->tray_count < SIM_MAX_TRAYS; i++) {
      const json_value_t *id = json_member(value->items[i], "id");

      if (json_is_number(id)) {
        sim->trays[sim->tray_count] = (uint8_t)json_number(id);
        sim->tray_count++;
      }
    }
  }
}

void sim_set_capabilities(sim_t *sim, const uint8_t *doc, size_t len)
{
  sim->doc = malloc(len > 0u ? len : 1u);
  if (sim->doc == NULL) {
    fprintf(stderr, "lpw1-sim: out of memory\n");
    exit(1);
  }
  if (len > 0u) {
    memcpy(sim->doc, doc, len);
  }
  sim->doc_len = len;
  sim_read_capabilities(sim);
}

/* ---- the pages of the job ---------------------------------------------------- */

static void sim_page_free(sim_page_t *page)
{
  int p;

  for (p = 0; p < SIM_MAX_PLANES; p++) {
    free(page->planes[p].bytes);
    page->planes[p].bytes = NULL;
    page->planes[p].len = 0;
    page->planes[p].cap = 0;
  }
  free(page->swaths);
  page->swaths = NULL;
  page->swath_count = 0;
  page->swath_cap = 0;
}

static void sim_drop_pages(sim_t *sim)
{
  size_t i;

  for (i = 0; i < sim->page_count; i++) {
    sim_page_free(&sim->pages[i]);
  }
  free(sim->pages);
  sim->pages = NULL;
  sim->page_count = 0;
  sim->page_cap = 0;
  sim->current = NULL;
}

/* The page of that number and side, made empty. */
static sim_page_t *sim_page_for(sim_t *sim, uint32_t page_no, uint8_t side)
{
  size_t i;

  for (i = 0; i < sim->page_count; i++) {
    if (sim->pages[i].page_no == page_no && sim->pages[i].side == side) {
      sim_page_free(&sim->pages[i]);
      memset(&sim->pages[i], 0, sizeof sim->pages[i]);
      return &sim->pages[i];
    }
  }
  if (sim->page_count == sim->page_cap) {
    size_t next = (sim->page_cap == 0u) ? 4u : sim->page_cap * 2u;
    sim_page_t *grown = realloc(sim->pages, next * sizeof *grown);

    if (grown == NULL) {
      return NULL;
    }
    sim->pages = grown;
    sim->page_cap = next;
  }
  memset(&sim->pages[sim->page_count], 0, sizeof sim->pages[0]);
  sim->page_count++;
  return &sim->pages[sim->page_count - 1u];
}

/* Make room for `rows` rows of every plane. */
static int sim_page_reserve(sim_page_t *page, uint32_t rows)
{
  size_t need = (size_t)rows * page->row_bytes;
  int p;

  for (p = 0; p < page->plane_count; p++) {
    sim_plane_t *plane = &page->planes[p];

    if (need > plane->cap) {
      size_t cap = (plane->cap == 0u) ? 1024u : plane->cap;
      uint8_t *grown;

      while (cap < need) {
        cap *= 2u;
      }
      grown = realloc(plane->bytes, cap);
      if (grown == NULL) {
        return 0;
      }
      plane->bytes = grown;
      plane->cap = cap;
    }
    if (plane->len < need) {
      memset(plane->bytes + plane->len, 0, need - plane->len);
      plane->len = need;
    }
  }
  return 1;
}

/* Keep the swath and the digest of its data: the digest is the one of the
 * protocol (protocol/lpw1.py, data_digest). */
static int sim_page_add_swath(sim_page_t *page, const lp_swath_t *swath)
{
  sim_swath_t *entry;

  if (page->swath_count == page->swath_cap) {
    size_t next = (page->swath_cap == 0u) ? 8u : page->swath_cap * 2u;
    sim_swath_t *grown = realloc(page->swaths, next * sizeof *grown);

    if (grown == NULL) {
      return 0;
    }
    page->swaths = grown;
    page->swath_cap = next;
  }
  entry = &page->swaths[page->swath_count];
  entry->row = swath->row;
  entry->rows = swath->rows;
  lp_sha256_hex(swath->data, swath->data_len, entry->digest);
  page->swath_count++;
  return 1;
}

/* Put the rows of a swath into the planes of its page.  The planes of a swath
 * are interleaved row by row when the capabilities say so, and one after the
 * other when they do not (docs/PROTOCOL.md, Open question 9). */
static void sim_page_add_rows(sim_page_t *page, uint32_t row, const uint8_t *data, uint32_t rows)
{
  uint32_t r;
  int p;

  for (r = 0; r < rows; r++) {
    for (p = 0; p < page->plane_count; p++) {
      size_t offset;

      if (page->interleaved) {
        offset = ((size_t)r * page->plane_count + (size_t)p) * page->row_bytes;
      } else {
        offset = ((size_t)p * rows + r) * page->row_bytes;
      }
      memcpy(page->planes[p].bytes + (size_t)(row + r) * page->row_bytes, data + offset,
             page->row_bytes);
    }
  }
}

/* ---- the frames the host sends ----------------------------------------------- */

static void sim_on_hello(sim_t *sim, const lp_frame_t *frame)
{
  uint8_t *payload;
  uint32_t len = (uint32_t)sim->doc_len;

  (void)frame;
  payload = malloc((size_t)len + 4u);
  if (payload == NULL) {
    return;
  }
  payload[0] = (uint8_t)(len & 0xFFu);
  payload[1] = (uint8_t)((len >> 8) & 0xFFu);
  payload[2] = (uint8_t)((len >> 16) & 0xFFu);
  payload[3] = (uint8_t)((len >> 24) & 0xFFu);
  if (len > 0u) {
    memcpy(payload + 4, sim->doc, len);
  }
  sim_send(sim, LP_T_HELLO, payload, len + 4u);
  free(payload);
}

/* The job cannot be printed: the printer says why and drops what it holds. */
static void sim_fail_job(sim_t *sim, uint16_t code, const char *message)
{
  sim->failed = 1;
  sim->error_code = code;
  sim_send_error(sim, sim->job_id, code, message);
  sim_drop_pages(sim);
  sim_send_state(sim, LP_S_ERROR, 0);
}

static void sim_on_job_start(sim_t *sim, const lp_frame_t *frame)
{
  lp_job_t job;

  if (lp_job_decode(frame->payload, frame->length, &job) != LP_OK) {
    sim_send_error(sim, sim->job_id, LP_E_PROTOCOL, "a job start without a job id");
    return;
  }
  sim_drop_pages(sim);
  sim->job_open = 1;
  sim->job_id = job.job_id;
  sim->outstanding = 0;
  sim->failed = 0;
  sim->error_code = 0;
  sim_send_state(sim, LP_S_PRINTING, 0);
}

static void sim_on_page(sim_t *sim, const lp_frame_t *frame)
{
  lp_page_t header;
  sim_page_t *page;
  const char *const *planes;
  uint8_t plane_count;
  int p;

  if (sim->failed) {
    /* The job cannot be printed: the printer has said so and ignores the
     * rest of the job. */
    return;
  }
  if (lp_page_decode(frame->payload, frame->length, &header) != LP_OK) {
    sim_fail_job(sim, LP_E_PROTOCOL, "a page header of the wrong size");
    return;
  }
  if (header.side != LP_SIDE_FRONT && header.side != LP_SIDE_BACK) {
    sim_fail_job(sim, LP_E_PROTOCOL, "bad side");
    return;
  }
  plane_count = sim_plane_count_of(header.plane_set);
  if (plane_count == 0u) {
    char message[64];

    snprintf(message, sizeof message, "plane set %u", header.plane_set);
    sim_fail_job(sim, LP_E_UNSUPPORTED, message);
    return;
  }
  if (header.plane_count != plane_count) {
    sim_fail_job(sim, LP_E_PROTOCOL, "plane_count does not match plane_set");
    return;
  }
  if (!sim_has_colour_set(sim, header.plane_set)) {
    sim_fail_job(sim, LP_E_UNSUPPORTED, "the plane set is not among the printer's colour sets");
    return;
  }
  if (!sim_has_planes(sim, header.plane_set)) {
    sim_fail_job(sim, LP_E_UNSUPPORTED, "a plane of the page is not installed");
    return;
  }
  if (sim->have_capabilities && sim->page_width_px > 0u) {
    if (header.width_px == 0u || header.width_px > sim->page_width_px) {
      sim_fail_job(sim, LP_E_UNSUPPORTED, "width_px out of range");
      return;
    }
    if (header.height_px == 0u || header.height_px > sim->page_height_px) {
      sim_fail_job(sim, LP_E_UNSUPPORTED, "height_px out of range");
      return;
    }
  }
  if (!sim_has_tray(sim, header.tray)) {
    char message[64];

    snprintf(message, sizeof message, "unknown tray %u", header.tray);
    sim_fail_job(sim, LP_E_UNSUPPORTED, message);
    return;
  }
  if (header.side == LP_SIDE_BACK && !sim->duplex) {
    sim_fail_job(sim, LP_E_UNSUPPORTED, "back side on a printer without duplex");
    return;
  }

  page = sim_page_for(sim, header.page_no, header.side);
  if (page == NULL) {
    sim_fail_job(sim, LP_E_MEMORY, "out of memory");
    return;
  }
  page->page_no = header.page_no;
  page->side = header.side;
  page->plane_set = header.plane_set;
  page->plane_count = plane_count;
  page->tray = header.tray;
  page->width_px = header.width_px;
  page->height_px = header.height_px;
  page->row_bytes = lp_row_bytes(header.width_px);
  page->interleaved = sim->planes_interleaved;
  planes = sim_planes_of(header.plane_set);
  for (p = 0; p < plane_count; p++) {
    snprintf(page->planes[p].name, sizeof page->planes[p].name, "%s", planes[p]);
  }
  sim->current = page;
  sim->tray = header.tray;
}

static void sim_on_swath(sim_t *sim, const lp_frame_t *frame)
{
  lp_swath_t swath;
  sim_page_t *page = sim->current;
  uint32_t row;
  uint32_t rows;

  if (sim->failed) {
    /* The job cannot be printed: the printer has said so and ignores the
     * rest of the job. */
    return;
  }
  if (lp_swath_decode(frame->payload, frame->length, &swath) != LP_OK) {
    sim_fail_job(sim, LP_E_PROTOCOL, "a swath of the wrong size");
    return;
  }
  if (!sim->job_open) {
    sim_send_error(sim, sim->job_id, LP_E_PROTOCOL, "a swath without a job");
    return;
  }
  if (swath.job_id != sim->job_id) {
    sim_fail_job(sim, LP_E_PROTOCOL, "a swath of another job");
    return;
  }
  if (page == NULL) {
    sim_fail_job(sim, LP_E_PROTOCOL, "a swath without a page");
    return;
  }
  if (swath.page_no != page->page_no || swath.width_px != page->width_px ||
      swath.plane_count != page->plane_count) {
    sim_fail_job(sim, LP_E_PROTOCOL, "a swath of the page does not fit its page");
    return;
  }
  if (swath.rows < 1u) {
    /* the rows of a swath are a u16, so the upper bound of the document
     * (65535) cannot be passed */
    sim_fail_job(sim, LP_E_PROTOCOL, "swath rows out of range");
    return;
  }
  if ((uint64_t)swath.row + (uint64_t)swath.rows > (uint64_t)page->height_px) {
    sim_fail_job(sim, LP_E_PROTOCOL, "swath reaches past the page");
    return;
  }
  if (swath.row_bytes != lp_row_bytes(swath.width_px)) {
    sim_fail_job(sim, LP_E_PROTOCOL, "swath row_bytes does not follow from width_px");
    return;
  }

  row = swath.row;
  rows = swath.rows;
  if (!page->have_rows) {
    page->first_row = row;
    page->have_rows = 1;
  }
  if (!sim_page_reserve(page, row + rows)) {
    sim_fail_job(sim, LP_E_MEMORY, "out of memory");
    return;
  }
  sim_page_add_rows(page, row, swath.data, rows);
  if (row + rows > page->rows_done) {
    page->rows_done = row + rows;
  }
  if (!sim_page_add_swath(page, &swath)) {
    sim_fail_job(sim, LP_E_MEMORY, "out of memory");
    return;
  }

  sim->outstanding++;
  if (sim->outstanding >= SIM_WINDOW_SWATHS) {
    sim->outstanding = 0;
    sim_send_data_ack(sim);
  }
}

static void sim_on_job_end(sim_t *sim, const lp_frame_t *frame)
{
  lp_job_t job;

  if (lp_job_decode(frame->payload, frame->length, &job) != LP_OK) {
    sim_send_error(sim, sim->job_id, LP_E_PROTOCOL, "a job end without a job id");
    return;
  }
  if (!sim->job_open || job.job_id != sim->job_id) {
    sim_send_error(sim, sim->job_id, LP_E_PROTOCOL, "a job end of another job");
    return;
  }
  sim_send_progress(sim);
}

static void sim_on_cancel(sim_t *sim, const lp_frame_t *frame)
{
  lp_job_t job;

  if (lp_job_decode(frame->payload, frame->length, &job) != LP_OK) {
    sim_send_error(sim, sim->job_id, LP_E_PROTOCOL, "a cancel without a job id");
    return;
  }
  if (!sim->job_open || job.job_id != sim->job_id) {
    /* The printer holds no such job: there is nothing to cancel and nothing
     * to say (docs/DECISIONS.md, D1). */
    return;
  }
  sim->job_open = 0;
  sim->outstanding = 0;
  sim_drop_pages(sim);
  sim_send_state(sim, LP_S_IDLE, 0);
}

/* ---- writing the pages ------------------------------------------------------- */

/* The bytes of a plane: the rows the printer received, from the first one. */
static const uint8_t *sim_plane_bytes(const sim_page_t *page, int plane, size_t *len)
{
  static const uint8_t empty[1] = { 0 };
  uint32_t rows = page->rows_done - page->first_row;

  *len = (size_t)rows * page->row_bytes;
  if (page->planes[plane].bytes == NULL) {
    return empty; /* the page got no swath at all */
  }
  return page->planes[plane].bytes + (size_t)page->first_row * page->row_bytes;
}

/* The bytes of a page: the planes, one after the other. */
static uint8_t *sim_page_bytes(const sim_page_t *page, size_t *len)
{
  size_t total = 0;
  uint8_t *out;
  size_t at = 0;
  int p;

  for (p = 0; p < page->plane_count; p++) {
    size_t plane_len = 0;

    (void)sim_plane_bytes(page, p, &plane_len);
    total += plane_len;
  }
  out = malloc(total > 0u ? total : 1u);
  if (out == NULL) {
    *len = 0;
    return NULL;
  }
  for (p = 0; p < page->plane_count; p++) {
    size_t plane_len = 0;
    const uint8_t *bytes = sim_plane_bytes(page, p, &plane_len);

    memcpy(out + at, bytes, plane_len);
    at += plane_len;
  }
  *len = total;
  return out;
}

/* The digest of some bytes, in the shape the protocol uses. */
static void sim_digest(const uint8_t *data, size_t len, char hex[65])
{
  lp_sha256_hex(data, len, hex);
}

static int sim_write_page(sim_t *sim, const sim_page_t *page)
{
  uint32_t rows = page->rows_done - page->first_row;
  int p;

  for (p = 0; p < page->plane_count; p++) {
    char name[64];
    char path[1024];
    size_t len = 0;
    const uint8_t *bytes = sim_plane_bytes(page, p, &len);
    FILE *file;

    snprintf(name, sizeof name, "page-%04u-side-%u-%s.pbm", page->page_no, page->side,
             page->planes[p].name);
    snprintf(path, sizeof path, "%s/%s", sim->out_dir, name);
    file = fopen(path, "wb");
    if (file == NULL) {
      fprintf(stderr, "lpw1-sim: cannot write %s\n", path);
      return 0;
    }
    fprintf(file, "P4\n%u %u\n", (unsigned)page->width_px, (unsigned)rows);
    if (len > 0u) {
      fwrite(bytes, 1, len, file);
    }
    fclose(file);
  }
  return 1;
}

/* The JSON file the commit step writes: the pages and the digest of what was
 * printed.  The digest is the one of the protocol: the number of bytes and
 * their SHA-256 (protocol/lpw1.py, data_digest). */
static int sim_write_json(sim_t *sim)
{
  char path[1024];
  FILE *file;
  size_t i;
  size_t total = 0;
  uint8_t *all;
  size_t at = 0;
  char hex[65];
  int first_page = 1;

  for (i = 0; i < sim->page_count; i++) {
    size_t len = 0;
    uint8_t *bytes = sim_page_bytes(&sim->pages[i], &len);

    if (bytes == NULL) {
      return 0;
    }
    total += len;
    free(bytes);
  }
  all = malloc(total > 0u ? total : 1u);
  if (all == NULL) {
    return 0;
  }

  snprintf(path, sizeof path, "%s/pages.json", sim->out_dir);
  file = fopen(path, "wb");
  if (file == NULL) {
    fprintf(stderr, "lpw1-sim: cannot write %s\n", path);
    free(all);
    return 0;
  }

  fprintf(file, "{\n");
  fprintf(file, " \"job_id\": %u,\n", sim->job_id);
  fprintf(file, " \"pages\": [\n");
  for (i = 0; i < sim->page_count; i++) {
    const sim_page_t *page = &sim->pages[i];
    uint32_t rows = page->rows_done - page->first_row;
    size_t len = 0;
    uint8_t *bytes = sim_page_bytes(page, &len);
    size_t s;
    int p;

    if (bytes == NULL) {
      fclose(file);
      free(all);
      return 0;
    }
    memcpy(all + at, bytes, len);
    at += len;
    sim_digest(bytes, len, hex);

    if (!first_page) {
      fprintf(file, ",\n");
    }
    first_page = 0;
    fprintf(file, "  {\n");
    fprintf(file, "   \"page_no\": %u,\n", page->page_no);
    fprintf(file, "   \"side\": %u,\n", page->side);
    fprintf(file, "   \"plane_set\": %u,\n", page->plane_set);
    fprintf(file, "   \"width_px\": %u,\n", page->width_px);
    fprintf(file, "   \"height_px\": %u,\n", page->height_px);
    fprintf(file, "   \"rows\": %u,\n", rows);
    fprintf(file, "   \"swaths\": [\n");
    for (s = 0; s < page->swath_count; s++) {
      const sim_swath_t *swath = &page->swaths[s];

      fprintf(file,
              "    {\"row\": %u, \"rows\": %u, \"digest\": {\"bytes\": %lu, \"sha256\": \"%s\"}}",
              swath->row, swath->rows,
              (unsigned long)((size_t)swath->rows * page->plane_count * page->row_bytes),
              swath->digest);
      if (s + 1u < page->swath_count) {
        fprintf(file, ",");
      }
      fprintf(file, "\n");
    }
    fprintf(file, "   ],\n");
    fprintf(file, "   \"planes\": [\n");
    for (p = 0; p < page->plane_count; p++) {
      size_t plane_len = 0;
      const uint8_t *plane_bytes = sim_plane_bytes(page, p, &plane_len);
      char plane_hex[65];

      sim_digest(plane_bytes, plane_len, plane_hex);
      fprintf(file, "    {\"plane\": \"%s\", \"file\": \"page-%04u-side-%u-%s.pbm\", ",
              page->planes[p].name, page->page_no, page->side, page->planes[p].name);
      fprintf(file, "\"digest\": {\"bytes\": %lu, \"sha256\": \"%s\"}}", (unsigned long)plane_len,
              plane_hex);
      if (p + 1 < page->plane_count) {
        fprintf(file, ",");
      }
      fprintf(file, "\n");
    }
    fprintf(file, "   ],\n");
    fprintf(file, "   \"digest\": {\"bytes\": %lu, \"sha256\": \"%s\"}\n", (unsigned long)len,
            hex);
    fprintf(file, "  }");
    free(bytes);
  }
  sim_digest(all, total, hex);
  fprintf(file, "\n ],\n");
  fprintf(file, " \"digest\": {\"bytes\": %lu, \"sha256\": \"%s\"}\n", (unsigned long)total, hex);
  fprintf(file, "}\n");
  fclose(file);
  free(all);
  return 1;
}

static void sim_on_commit(sim_t *sim, const lp_frame_t *frame)
{
  lp_job_t job;

  if (lp_job_decode(frame->payload, frame->length, &job) != LP_OK) {
    sim_send_error(sim, sim->job_id, LP_E_PROTOCOL, "a commit without a job id");
    return;
  }
  if (!sim->job_open || job.job_id != sim->job_id) {
    sim_send_error(sim, sim->job_id, LP_E_PROTOCOL, "a commit of another job");
    return;
  }

  sim->job_open = 0;
  sim->outstanding = 0;
  if (sim->failed) {
    /* The job could not be printed: nothing is written and the printer says
     * that it is in the error state. */
    sim_drop_pages(sim);
    sim_send_state(sim, LP_S_ERROR, 0);
    return;
  }
  {
    size_t i;
    int written = 1;

    for (i = 0; i < sim->page_count; i++) {
      if (!sim_write_page(sim, &sim->pages[i])) {
        written = 0;
      }
    }
    if (written && !sim_write_json(sim)) {
      written = 0;
    }
    if (!written) {
      sim->failed = 1;
      sim->error_code = LP_E_IO;
      sim_send_error(sim, sim->job_id, LP_E_IO, "the pages could not be written");
      sim_drop_pages(sim);
      sim_send_state(sim, LP_S_ERROR, 0);
      return;
    }
  }
  /* The state is sent before the pages are given back: it says how many
   * pages were committed. */
  sim_send_state(sim, LP_S_IDLE, 1);
  sim_drop_pages(sim);
}

/* ---- the printer -------------------------------------------------------------- */

void sim_init(sim_t *sim, FILE *out, const char *out_dir)
{
  memset(sim, 0, sizeof *sim);
  sim->out = out;
  sim->out_dir = out_dir;
  sim->planes_interleaved = 1;
  sim->duplex = 1;
  sim->tray = 1;
}

void sim_free(sim_t *sim)
{
  sim_drop_pages(sim);
  json_free(sim->capabilities);
  sim->capabilities = NULL;
  free(sim->doc);
  sim->doc = NULL;
  sim->doc_len = 0;
}

void sim_handle_frame(sim_t *sim, const lp_frame_t *frame)
{
  switch (frame->type) {
    case LP_T_HELLO:
      sim_on_hello(sim, frame);
      break;
    case LP_T_JOB_START:
      sim_on_job_start(sim, frame);
      break;
    case LP_T_PAGE:
      sim_on_page(sim, frame);
      break;
    case LP_T_SWATH:
      sim_on_swath(sim, frame);
      break;
    case LP_T_JOB_END:
      sim_on_job_end(sim, frame);
      break;
    case LP_T_COMMIT:
      sim_on_commit(sim, frame);
      break;
    case LP_T_CANCEL:
      sim_on_cancel(sim, frame);
      break;
    case LP_T_DEBUG:
      /* The document says nothing about a DEBUG frame: it is left alone. */
      break;
    default:
      /* The stream reader refuses the frames it does not know before they
       * reach this point (docs/DECISIONS.md, D5). */
      break;
  }
}

void sim_report(sim_t *sim, lp_status_t status, uint64_t offset)
{
  char message[128];

  snprintf(message, sizeof message, "%s at stream offset %llu", lp_status_name(status),
           (unsigned long long)offset);
  sim_send_error(sim, sim->job_id, lp_status_error_code(status), message);
}

void sim_truncated(sim_t *sim)
{
  sim_send_error(sim, sim->job_id, LP_E_PROTOCOL, "truncated frame");
}
