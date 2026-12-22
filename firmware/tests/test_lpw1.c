/* SPDX-License-Identifier: GPL-3.0-or-later
 *
 * The unit tests of the LPW-1 library: the framing, the payload layouts and
 * the streaming parser.  The golden vectors have their own program,
 * test_vectors.c.
 */
#include "lpw1.h"

#include "check.h"

#include <string.h>

static uint32_t read_u32(const uint8_t *p)
{
  return (uint32_t)p[0] | ((uint32_t)p[1] << 8) | ((uint32_t)p[2] << 16) | ((uint32_t)p[3] << 24);
}

static uint16_t read_u16(const uint8_t *p)
{
  return (uint16_t)((uint16_t)p[0] | ((uint16_t)p[1] << 8));
}

/* ---- the checksum --------------------------------------------------------- */

static void test_crc(void)
{
  const uint8_t check[] = "123456789";
  CHECK_INT(lp_crc32(check, 9), 0xCBF43926u);
  CHECK_INT(lp_crc32((const uint8_t *)"", 0), 0u);
}

/* ---- framing -------------------------------------------------------------- */

static void test_frame_layout(void)
{
  uint8_t raw[64];
  size_t len = 0;
  const uint8_t payload[4] = { 0x2a, 0x00, 0x00, 0x00 };
  const uint8_t header[12] = {
    'L', 'P', 'W', '1', 0x01, LP_T_JOB_START, 0x00, 0x00, 0x04, 0x00, 0x00, 0x00
  };

  CHECK_STATUS(lp_frame_encode(LP_T_JOB_START, 0, payload, 4, raw, sizeof raw, &len), LP_OK);
  CHECK_INT(len, 20);
  CHECK_MEM(raw, header, 12);
  CHECK_MEM(raw + 12, payload, 4);
  /* the checksum covers the header and the payload */
  CHECK_INT(read_u32(raw + 16), lp_crc32(raw, 16));
}

static void test_flags_are_little_endian(void)
{
  uint8_t raw[64];
  size_t len = 0;
  lp_frame_t frame;
  size_t used = 0;

  CHECK_STATUS(lp_frame_encode(LP_T_DEBUG, 0x0102, (const uint8_t *)"x", 1, raw, sizeof raw, &len), LP_OK);
  CHECK_INT(raw[6], 0x02);
  CHECK_INT(raw[7], 0x01);
  CHECK_STATUS(lp_frame_decode(raw, len, LP_DIR_ANY, &frame, &used), LP_OK);
  CHECK_INT(frame.type, LP_T_DEBUG);
  CHECK_INT(frame.flags, 0x0102);
  CHECK_INT(frame.length, 1);
  CHECK_INT(used, len);
}

static void test_round_trip_every_type(void)
{
  static const uint8_t types[] = {
    LP_T_HELLO, LP_T_PAGE, LP_T_SWATH, LP_T_JOB_START, LP_T_JOB_END, LP_T_COMMIT,
    LP_T_CANCEL, LP_T_STATE, LP_T_PROGRESS, LP_T_ERROR, LP_T_DATA_ACK, LP_T_DEBUG
  };
  const uint8_t payload[3] = { 0x00, 0x01, 0xff };
  size_t i;

  for (i = 0; i < sizeof types / sizeof types[0]; i++) {
    uint8_t raw[64];
    size_t len = 0;
    size_t used = 0;
    lp_frame_t frame;

    CHECK_STATUS(lp_frame_encode(types[i], 0, payload, 3, raw, sizeof raw, &len), LP_OK);
    CHECK_STATUS(lp_frame_decode(raw, len, LP_DIR_ANY, &frame, &used), LP_OK);
    CHECK_INT(frame.type, types[i]);
    CHECK_INT(frame.length, 3);
    CHECK_MEM(frame.payload, payload, 3);
    CHECK_INT(used, len);
    CHECK(lp_type_name(types[i]) != NULL);
  }
}

static void test_crc_mismatch_is_reported(void)
{
  uint8_t raw[64];
  size_t len = 0;
  size_t used = 0;
  lp_frame_t frame;

  CHECK_STATUS(lp_frame_encode(LP_T_COMMIT, 0, (const uint8_t *)"\x01\x00\x00\x00", 4,
                               raw, sizeof raw, &len), LP_OK);
  raw[13] ^= 0x40;
  CHECK_STATUS(lp_frame_decode(raw, len, LP_DIR_ANY, &frame, &used), LP_ERR_CRC);
}

static void test_bad_magic_and_version(void)
{
  uint8_t raw[64];
  size_t len = 0;
  size_t used = 0;
  lp_frame_t frame;

  CHECK_STATUS(lp_frame_encode(LP_T_COMMIT, 0, (const uint8_t *)"\x00\x00\x00\x00", 4,
                               raw, sizeof raw, &len), LP_OK);
  raw[0] = 0x58;
  CHECK_STATUS(lp_frame_decode(raw, len, LP_DIR_ANY, &frame, &used), LP_ERR_MAGIC);
  raw[0] = 'L';
  raw[4] = 2;
  CHECK_STATUS(lp_frame_decode(raw, len, LP_DIR_ANY, &frame, &used), LP_ERR_VERSION);
}

static void test_truncated_frame_is_flagged(void)
{
  static const uint8_t zeros[20] = { 0 };
  uint8_t raw[64];
  size_t len = 0;
  size_t cut;
  size_t used = 0;
  lp_frame_t frame;

  CHECK_STATUS(lp_frame_encode(LP_T_PAGE, 0, zeros, sizeof zeros, raw, sizeof raw, &len), LP_OK);
  for (cut = 1; cut < len; cut++) {
    CHECK_STATUS(lp_frame_decode(raw, len - cut, LP_DIR_ANY, &frame, &used), LP_ERR_TRUNCATED);
  }
}

static void test_empty_payload_frame_is_legal(void)
{
  uint8_t raw[64];
  size_t len = 0;
  size_t used = 0;
  lp_frame_t frame;

  CHECK_STATUS(lp_frame_encode(LP_T_HELLO, 0, NULL, 0, raw, sizeof raw, &len), LP_OK);
  CHECK_INT(len, 16);
  CHECK_STATUS(lp_frame_decode(raw, len, LP_DIR_ANY, &frame, &used), LP_OK);
  CHECK_INT(frame.length, 0);
  CHECK(frame.payload == NULL);
}

static void test_payload_limit_is_enforced(void)
{
  uint8_t raw[64];
  size_t len = 0;

  CHECK_STATUS(lp_frame_encode(LP_T_SWATH, 0, NULL, LP_MAX_PAYLOAD + 1u, raw, sizeof raw, &len),
               LP_ERR_OVERSIZE);
  /* a header that announces a payload larger than the limit */
  CHECK_STATUS(lp_header_encode(LP_T_SWATH, 0, LP_MAX_PAYLOAD + 1u, raw), LP_OK);
  {
    size_t used = 0;
    lp_frame_t frame;
    CHECK_STATUS(lp_frame_decode(raw, 12, LP_DIR_ANY, &frame, &used), LP_ERR_OVERSIZE);
  }
}

static void test_known_types_and_directions(void)
{
  uint8_t raw[64];
  size_t len = 0;
  size_t used = 0;
  lp_frame_t frame;

  CHECK(lp_type_is_known(LP_T_HELLO));
  CHECK(!lp_type_is_known(0xEE));
  CHECK(lp_type_allowed(LP_T_JOB_START, LP_DIR_HOST_TO_PRINTER));
  CHECK(!lp_type_allowed(LP_T_JOB_START, LP_DIR_PRINTER_TO_HOST));
  CHECK(lp_type_allowed(LP_T_STATE, LP_DIR_PRINTER_TO_HOST));
  CHECK(!lp_type_allowed(LP_T_STATE, LP_DIR_HOST_TO_PRINTER));
  CHECK(lp_type_allowed(LP_T_DEBUG, LP_DIR_HOST_TO_PRINTER));
  CHECK(lp_type_allowed(LP_T_DEBUG, LP_DIR_PRINTER_TO_HOST));
  CHECK(lp_type_allowed(LP_T_HELLO, LP_DIR_ANY));
  CHECK(!lp_type_allowed(0xEE, LP_DIR_ANY));

  /* a frame in the wrong direction is refused */
  CHECK_STATUS(lp_frame_encode(LP_T_JOB_START, 0, (const uint8_t *)"\x07\x00\x00\x00", 4,
                               raw, sizeof raw, &len), LP_OK);
  CHECK_STATUS(lp_frame_decode(raw, len, LP_DIR_HOST_TO_PRINTER, &frame, &used), LP_OK);
  CHECK_STATUS(lp_frame_decode(raw, len, LP_DIR_PRINTER_TO_HOST, &frame, &used), LP_ERR_DIRECTION);

  /* an unknown type is refused */
  CHECK_STATUS(lp_frame_encode(0xEE, 0, NULL, 0, raw, sizeof raw, &len), LP_OK);
  CHECK_STATUS(lp_frame_decode(raw, len, LP_DIR_ANY, &frame, &used), LP_ERR_TYPE);
}

/* ---- the payloads ---------------------------------------------------------- */

static void test_page_layout(void)
{
  lp_page_t page;
  lp_page_t back;
  uint8_t body[LP_PAGE_PAYLOAD_SIZE];

  memset(&page, 0, sizeof page);
  page.job_id = 7;
  page.page_no = 2;
  page.side = LP_SIDE_BACK;
  page.tray = 1;
  page.plane_set = LP_PLANE_SET_CMYK;
  page.width_px = 4961;
  page.height_px = 7016;
  page.plane_count = 4;

  CHECK_STATUS(lp_page_encode(&page, body), LP_OK);
  CHECK_INT(read_u32(body + 0), 7);
  CHECK_INT(read_u32(body + 4), 2);
  CHECK_INT(body[8], LP_SIDE_BACK);
  CHECK_INT(body[9], 1);
  CHECK_INT(body[10], LP_PLANE_SET_CMYK);
  CHECK_INT(body[11], 0);
  CHECK_INT(read_u16(body + 12), 4961);
  CHECK_INT(read_u16(body + 14), 7016);
  CHECK_INT(read_u16(body + 16), 4);
  CHECK_INT(read_u16(body + 18), 0);

  CHECK_STATUS(lp_page_decode(body, sizeof body, &back), LP_OK);
  CHECK_INT(back.job_id, 7);
  CHECK_INT(back.page_no, 2);
  CHECK_INT(back.side, LP_SIDE_BACK);
  CHECK_INT(back.tray, 1);
  CHECK_INT(back.plane_set, LP_PLANE_SET_CMYK);
  CHECK_INT(back.width_px, 4961);
  CHECK_INT(back.height_px, 7016);
  CHECK_INT(back.plane_count, 4);
  CHECK_INT(back.reserved, 0);
  CHECK_INT(back.reserved2, 0);
}

static void test_swath_layout(void)
{
  lp_swath_t swath;
  lp_swath_t back;
  uint8_t body[64];
  uint8_t data[32];
  size_t len = 0;
  size_t i;

  for (i = 0; i < sizeof data; i++) {
    data[i] = (uint8_t)i;
  }
  memset(&swath, 0, sizeof swath);
  swath.job_id = 1;
  swath.page_no = 1;
  swath.row = 100;
  swath.rows = 4;
  swath.width_px = 64;
  swath.plane_count = 1;
  swath.row_bytes = 8;
  swath.data = data;
  swath.data_len = sizeof data;

  CHECK_STATUS(lp_swath_encode(&swath, body, sizeof body, &len), LP_OK);
  CHECK_INT(len, LP_SWATH_HEADER_SIZE + sizeof data);
  CHECK_INT(read_u32(body + 0), 1);
  CHECK_INT(read_u32(body + 4), 1);
  CHECK_INT(read_u32(body + 8), 100);
  CHECK_INT(read_u16(body + 12), 4);
  CHECK_INT(read_u16(body + 14), 64);
  CHECK_INT(read_u16(body + 16), 1);
  CHECK_INT(read_u16(body + 18), 8);
  CHECK_MEM(body + LP_SWATH_HEADER_SIZE, data, sizeof data);

  CHECK_STATUS(lp_swath_decode(body, len, &back), LP_OK);
  CHECK_INT(back.row, 100);
  CHECK_INT(back.rows, 4);
  CHECK_INT(back.row_bytes, 8);
  CHECK_INT(back.data_len, sizeof data);
  CHECK_MEM(back.data, data, sizeof data);

  /* a raster that does not match the header is refused */
  CHECK_STATUS(lp_swath_decode(body, len - 1, &back), LP_ERR_PAYLOAD);
}

static void test_swath_keeps_the_row_bytes_of_the_caller(void)
{
  lp_swath_t swath;
  uint8_t body[64];
  size_t len = 0;

  /* the reference computes the row bytes from the width only when the caller
     does not pass them, and a caller that passes 0 passes 0 */
  memset(&swath, 0, sizeof swath);
  swath.job_id = 1;
  swath.page_no = 1;
  swath.row = 0;
  swath.rows = 1;
  swath.width_px = 9;
  swath.plane_count = 1;
  swath.row_bytes = 0;
  swath.data_len = 2;
  swath.data = (const uint8_t *)"\x00\x00";

  CHECK_STATUS(lp_swath_encode(&swath, body, sizeof body, &len), LP_OK);
  CHECK_INT(read_u16(body + 18), 0);

  /* the value the caller would pass for that width */
  CHECK_INT(lp_row_bytes(9), 2);
  swath.row_bytes = lp_row_bytes(9);
  CHECK_STATUS(lp_swath_encode(&swath, body, sizeof body, &len), LP_OK);
  CHECK_INT(read_u16(body + 18), 2);
}

static void test_byte_counts_are_made_in_64_bits(void)
{
  /* the reference: swath_data_bytes(65535, 65535, 65535) is
     35183298355200, the 32 bit product of the same numbers is 3221233664 */
  CHECK_INT(lp_swath_data_bytes(65535, 65535, 65535), 35183298355200LL);
  CHECK_INT(lp_row_bytes(65535), 8192);
  /* a width that does not fit in a row must not wrap */
  CHECK_INT(lp_row_bytes(0xFFFFFFFFu), 536870912u);
}

static void test_job_frames(void)
{
  static const uint8_t types[] = {
    LP_T_JOB_START, LP_T_JOB_END, LP_T_COMMIT, LP_T_CANCEL, LP_T_DATA_ACK
  };
  size_t i;

  for (i = 0; i < sizeof types / sizeof types[0]; i++) {
    lp_job_t job;
    lp_job_t back;
    uint8_t body[LP_JOB_PAYLOAD_SIZE];

    job.job_id = 0xDEADBEEFu;
    CHECK_STATUS(lp_job_encode(&job, body), LP_OK);
    CHECK_INT(read_u32(body), 0xDEADBEEFu);
    CHECK_STATUS(lp_job_decode(body, sizeof body, &back), LP_OK);
    CHECK_INT(back.job_id, 0xDEADBEEFu);
  }
}

static void test_state_layout(void)
{
  lp_state_t state;
  lp_state_t back;
  uint8_t body[LP_STATE_PAYLOAD_SIZE];

  memset(&state, 0, sizeof state);
  state.state = LP_S_PRINTING;
  state.tray = 1;
  state.duplex = 1;
  state.committed = 1;
  state.job_id = 9;
  state.pages_completed = 2;
  state.error_code = 0;

  CHECK_STATUS(lp_state_encode(&state, body), LP_OK);
  CHECK_INT(body[0], LP_S_PRINTING);
  CHECK_INT(body[1], 1);
  CHECK_INT(body[3], 1);
  CHECK_INT(body[6], 1);
  CHECK_INT(read_u32(body + 8), 9);
  CHECK_INT(read_u32(body + 12), 2);
  CHECK_INT(read_u32(body + 16), 0);

  CHECK_STATUS(lp_state_decode(body, sizeof body, &back), LP_OK);
  CHECK_INT(back.state, LP_S_PRINTING);
  CHECK_INT(back.tray, 1);
  CHECK_INT(back.duplex, 1);
  CHECK_INT(back.committed, 1);
  CHECK_INT(back.job_id, 9);
  CHECK_INT(back.pages_completed, 2);
  CHECK_INT(back.media, 0);
}

static void test_progress_layout(void)
{
  lp_progress_t progress;
  lp_progress_t back;
  uint8_t body[LP_PROGRESS_PAYLOAD_SIZE];

  progress.job_id = 5;
  progress.page_no = 1;
  progress.side = 0;
  progress.rows_done = 150;
  progress.rows_total = 7016;

  CHECK_STATUS(lp_progress_encode(&progress, body), LP_OK);
  CHECK_STATUS(lp_progress_decode(body, sizeof body, &back), LP_OK);
  CHECK_INT(back.job_id, 5);
  CHECK_INT(back.rows_done, 150);
  CHECK_INT(back.rows_total, 7016);
}

static void test_error_layout(void)
{
  /* the message of the golden vectors, in UTF-8; the string is split so that
     no hex escape runs into a hex digit */
  static const uint8_t message[] = "papier bloqu\xC3\xA9 \xC3\xA0 l'entr\xC3\xA9" "e";
  lp_error_t error;
  lp_error_t back;
  uint8_t body[128];
  size_t len = 0;

  error.job_id = 3;
  error.code = LP_E_JAM;
  error.message = message;
  error.message_len = (uint32_t)(sizeof message - 1u);

  CHECK_STATUS(lp_error_encode(&error, body, sizeof body, &len), LP_OK);
  CHECK_INT(len, LP_ERROR_HEADER_SIZE + sizeof message - 1u);
  CHECK_INT(read_u32(body + 0), 3);
  CHECK_INT(read_u16(body + 4), LP_E_JAM);
  CHECK_INT(read_u16(body + 6), sizeof message - 1u);

  CHECK_STATUS(lp_error_decode(body, len, &back), LP_OK);
  CHECK_INT(back.job_id, 3);
  CHECK_INT(back.code, LP_E_JAM);
  CHECK_INT(back.message_len, sizeof message - 1u);
  CHECK_MEM(back.message, message, sizeof message - 1u);

  /* a message that does not match its length is refused */
  CHECK_STATUS(lp_error_decode(body, len - 1, &back), LP_ERR_PAYLOAD);
}

static void test_debug_layout(void)
{
  static const uint8_t text[] = "hello";
  lp_debug_t debug;
  lp_debug_t back;
  uint8_t body[64];
  size_t len = 0;

  debug.channel = 3;
  debug.text = text;
  debug.text_len = (uint32_t)(sizeof text - 1u);

  CHECK_STATUS(lp_debug_encode(&debug, body, sizeof body, &len), LP_OK);
  CHECK_INT(len, LP_DEBUG_HEADER_SIZE + sizeof text - 1u);
  CHECK_INT(body[0], 3);
  CHECK_STATUS(lp_debug_decode(body, len, &back), LP_OK);
  CHECK_INT(back.channel, 3);
  CHECK_INT(back.text_len, sizeof text - 1u);
  CHECK_MEM(back.text, text, sizeof text - 1u);
}

static void test_hello_layout(void)
{
  static const uint8_t document[] = "{\"protocol\":1,\"model\":\"test\"}";
  lp_hello_t hello;
  lp_hello_t back;
  uint8_t body[128];
  size_t len = 0;

  hello.json = document;
  hello.json_len = (uint32_t)(sizeof document - 1u);

  CHECK_STATUS(lp_hello_encode(&hello, body, sizeof body, &len), LP_OK);
  CHECK_INT(len, LP_HELLO_HEADER_SIZE + sizeof document - 1u);
  CHECK_INT(read_u32(body), sizeof document - 1u);
  CHECK_STATUS(lp_hello_decode(body, len, &back), LP_OK);
  CHECK_INT(back.json_len, sizeof document - 1u);
  CHECK_MEM(back.json, document, sizeof document - 1u);

  /* a document that does not match its length is refused */
  CHECK_STATUS(lp_hello_decode(body, len - 1, &back), LP_ERR_PAYLOAD);
}

static void test_wrong_payload_size_is_rejected(void)
{
  uint8_t body[32];
  lp_state_t state;
  lp_page_t page;
  lp_swath_t swath;

  memset(body, 0, sizeof body);
  CHECK_STATUS(lp_state_decode(body, 19, &state), LP_ERR_PAYLOAD);
  CHECK_STATUS(lp_page_decode(body, 21, &page), LP_ERR_PAYLOAD);
  CHECK_STATUS(lp_swath_decode(body, 19, &swath), LP_ERR_PAYLOAD);
}

static void test_body_fields(void)
{
  lp_page_t page;
  uint8_t body[LP_PAGE_PAYLOAD_SIZE];
  lp_field_t fields[16];
  int count;

  memset(&page, 0, sizeof page);
  page.job_id = 7;
  page.page_no = 1;
  page.width_px = 4961;
  page.height_px = 7016;
  page.plane_count = 1;
  CHECK_STATUS(lp_page_encode(&page, body), LP_OK);

  count = lp_body_fields(LP_T_PAGE, body, sizeof body, fields, 16);
  CHECK_INT(count, 10);
  if (count == 10) {
    CHECK_STR(fields[0].name, "job_id");
    CHECK_INT(fields[0].value, 7);
    CHECK_STR(fields[1].name, "page_no");
    CHECK_INT(fields[1].value, 1);
    CHECK_STR(fields[6].name, "width_px");
    CHECK_INT(fields[6].value, 4961);
    CHECK_STR(fields[8].name, "plane_count");
    CHECK_INT(fields[8].value, 1);
  }
}

/* ---- the raster helpers ---------------------------------------------------- */

static void test_pack_row(void)
{
  uint8_t bits[10] = { 1, 0, 0, 0, 0, 0, 0, 0, 0, 1 };
  uint8_t packed[4];
  uint8_t back[10];
  size_t len = 0;

  CHECK_STATUS(lp_pack_row(bits, 10, packed, sizeof packed, &len), LP_OK);
  CHECK_INT(len, 2);
  CHECK_INT(packed[0], 0x80);
  CHECK_INT(packed[1], 0x40);

  CHECK_STATUS(lp_unpack_row(packed, 10, back, sizeof back), LP_OK);
  CHECK_MEM(back, bits, sizeof bits);
}

static void test_row_bytes(void)
{
  CHECK_INT(lp_row_bytes(8), 1);
  CHECK_INT(lp_row_bytes(9), 2);
  CHECK_INT(lp_row_bytes(4961), 621);
  CHECK_INT(lp_row_bytes(4800), 600);
  CHECK_INT(lp_swath_data_bytes(50, 4, 4961), 50 * 4 * 621);
}

/* ---- the streaming parser ---------------------------------------------------- */

typedef struct {
  uint8_t     types[32];
  uint64_t    offsets[32];
  size_t      count;
  lp_status_t errors[32];
  uint64_t    error_offsets[32];
  size_t      error_count;
} collector_t;

static void collect_frame(void *user, const lp_frame_t *frame, uint64_t offset)
{
  collector_t *c = (collector_t *)user;
  if (c->count < sizeof c->types / sizeof c->types[0]) {
    c->types[c->count] = frame->type;
    c->offsets[c->count] = offset;
  }
  c->count++;
}

static void collect_error(void *user, lp_status_t status, uint64_t offset)
{
  collector_t *c = (collector_t *)user;
  if (c->error_count < sizeof c->errors / sizeof c->errors[0]) {
    c->errors[c->error_count] = status;
    c->error_offsets[c->error_count] = offset;
  }
  c->error_count++;
}

/* A feed of the stream for the tests that do not care how many bytes were
 * taken: the count is never NULL (docs/DECISIONS.md, D4, rule 1). */
static lp_status_t feed(lp_stream_t *parser, const uint8_t *data, size_t len)
{
  size_t consumed = 0;

  return lp_stream_feed(parser, data, len, &consumed);
}

/* Say what the parser read: the type of every frame and the place it was at
 * in the stream.  A test that counts the frames prints them when it finds
 * another number than it expects. */
static void print_frames(const collector_t *seen)
{
  size_t i;

  fprintf(stderr, "the frames the parser read: %lu\n", (unsigned long)seen->count);
  for (i = 0; i < seen->count && i < sizeof seen->types / sizeof seen->types[0]; i++) {
    fprintf(stderr, "  frame %lu: type=%u offset=%llu\n", (unsigned long)i,
            seen->types[i], (unsigned long long)seen->offsets[i]);
  }
}

static void test_stream_splits_and_resyncs(void)
{
  uint8_t a[64];
  uint8_t b[64];
  size_t len_a = 0;
  size_t len_b = 0;
  uint8_t stream_buf[256];
  uint8_t garbage[5] = { 0x00, 0x11, 'L', 'P', 'W' };
  uint8_t whole[256];
  size_t whole_len = 0;
  collector_t seen;
  lp_stream_t parser;
  size_t i;

  CHECK_STATUS(lp_frame_encode(LP_T_JOB_START, 0, (const uint8_t *)"\x07\x00\x00\x00", 4,
                               a, sizeof a, &len_a), LP_OK);
  CHECK_STATUS(lp_frame_encode(LP_T_DATA_ACK, 0, (const uint8_t *)"\x07\x00\x00\x00", 4,
                               b, sizeof b, &len_b), LP_OK);
  memcpy(whole, garbage, sizeof garbage);
  memcpy(whole + sizeof garbage, a, len_a);
  memcpy(whole + sizeof garbage + len_a, b, len_b);
  whole_len = sizeof garbage + len_a + len_b;

  memset(&seen, 0, sizeof seen);
  lp_stream_init(&parser, stream_buf, sizeof stream_buf, LP_DIR_ANY);
  parser.on_frame = collect_frame;
  parser.on_error = collect_error;
  parser.user = &seen;

  for (i = 0; i < whole_len; i += 3u) {
    size_t chunk = (whole_len - i < 3u) ? whole_len - i : 3u;
    CHECK_STATUS(feed(&parser, whole + i, chunk), LP_OK);
  }
  CHECK_INT(seen.count, 2);
  if (seen.count == 2) {
    CHECK_INT(seen.types[0], LP_T_JOB_START);
    CHECK_INT(seen.types[1], LP_T_DATA_ACK);
  }
  CHECK(seen.error_count > 0);
  CHECK_INT(seen.errors[0], LP_ERR_MAGIC);
  CHECK_INT(lp_stream_buffered(&parser), 0);
}

static void test_stream_waits_for_a_complete_frame(void)
{
  uint8_t raw[64];
  size_t len = 0;
  uint8_t stream_buf[256];
  collector_t seen;
  lp_stream_t parser;
  size_t i;

  CHECK_STATUS(lp_frame_encode(LP_T_JOB_START, 0, (const uint8_t *)"\x07\x00\x00\x00", 4,
                               raw, sizeof raw, &len), LP_OK);

  memset(&seen, 0, sizeof seen);
  lp_stream_init(&parser, stream_buf, sizeof stream_buf, LP_DIR_ANY);
  parser.on_frame = collect_frame;
  parser.on_error = collect_error;
  parser.user = &seen;

  for (i = 0; i + 1u < len; i++) {
    CHECK_STATUS(feed(&parser, raw + i, 1), LP_OK);
    CHECK_INT(seen.count, 0); /* a partial frame waits for more */
  }
  CHECK_STATUS(feed(&parser, raw + len - 1u, 1), LP_OK);
  CHECK_INT(seen.count, 1);
  CHECK_INT(seen.types[0], LP_T_JOB_START);
  CHECK_INT(lp_stream_buffered(&parser), 0);
}

static void test_stream_skips_a_damaged_frame(void)
{
  uint8_t a[64];
  uint8_t b[64];
  size_t len_a = 0;
  size_t len_b = 0;
  uint8_t stream_buf[256];
  uint8_t whole[256];
  collector_t seen;
  lp_stream_t parser;

  CHECK_STATUS(lp_frame_encode(LP_T_JOB_START, 0, (const uint8_t *)"\x07\x00\x00\x00", 4,
                               a, sizeof a, &len_a), LP_OK);
  CHECK_STATUS(lp_frame_encode(LP_T_JOB_END, 0, (const uint8_t *)"\x07\x00\x00\x00", 4,
                               b, sizeof b, &len_b), LP_OK);
  a[14] ^= 0x01; /* damage the payload after the checksum was computed */
  memcpy(whole, a, len_a);
  memcpy(whole + len_a, b, len_b);

  memset(&seen, 0, sizeof seen);
  lp_stream_init(&parser, stream_buf, sizeof stream_buf, LP_DIR_ANY);
  parser.on_frame = collect_frame;
  parser.on_error = collect_error;
  parser.user = &seen;
  CHECK_STATUS(feed(&parser, whole, len_a + len_b), LP_OK);

  CHECK_INT(seen.count, 1);
  if (seen.count == 1) {
    CHECK_INT(seen.types[0], LP_T_JOB_END);
  }
  CHECK(seen.error_count > 0);
  CHECK_INT(seen.errors[0], LP_ERR_CRC);
}

static void test_stream_reports_oversize_and_bad_magic(void)
{
  uint8_t raw[64];
  uint8_t stream_buf[256];
  collector_t seen;
  lp_stream_t parser;

  /* a header that announces more than the limit allows */
  CHECK_STATUS(lp_header_encode(LP_T_SWATH, 0, LP_MAX_PAYLOAD + 1u, raw), LP_OK);
  memset(&seen, 0, sizeof seen);
  lp_stream_init(&parser, stream_buf, sizeof stream_buf, LP_DIR_ANY);
  parser.on_frame = collect_frame;
  parser.on_error = collect_error;
  parser.user = &seen;
  CHECK_STATUS(feed(&parser, raw, LP_HEADER_SIZE), LP_OK);
  CHECK_INT(seen.count, 0);
  CHECK_INT(seen.error_count, 1);
  if (seen.error_count == 1) {
    CHECK_INT(seen.errors[0], LP_ERR_OVERSIZE);
  }

  /* bytes that are not a frame at all: nothing is reported while no magic
     turns up, and the bytes are kept */
  memset(raw, 0x5a, sizeof raw);
  memset(&seen, 0, sizeof seen);
  lp_stream_init(&parser, stream_buf, sizeof stream_buf, LP_DIR_ANY);
  parser.on_frame = collect_frame;
  parser.on_error = collect_error;
  parser.user = &seen;
  CHECK_STATUS(feed(&parser, raw, 32), LP_OK);
  CHECK_INT(seen.count, 0);
  CHECK_INT(seen.error_count, 0);
}

static void test_stream_refuses_the_wrong_direction(void)
{
  uint8_t raw[64];
  size_t len = 0;
  uint8_t stream_buf[256];
  collector_t seen;
  lp_stream_t parser;

  CHECK_STATUS(lp_frame_encode(LP_T_JOB_START, 0, (const uint8_t *)"\x07\x00\x00\x00", 4,
                               raw, sizeof raw, &len), LP_OK);
  memset(&seen, 0, sizeof seen);
  lp_stream_init(&parser, stream_buf, sizeof stream_buf, LP_DIR_PRINTER_TO_HOST);
  parser.on_frame = collect_frame;
  parser.on_error = collect_error;
  parser.user = &seen;
  CHECK_STATUS(feed(&parser, raw, len), LP_OK);
  CHECK_INT(seen.count, 0);
  CHECK_INT(seen.error_count, 1);
  if (seen.error_count == 1) {
    CHECK_INT(seen.errors[0], LP_ERR_DIRECTION);
  }
}

static void write_u32(uint8_t *p, uint32_t value)
{
  p[0] = (uint8_t)(value & 0xFFu);
  p[1] = (uint8_t)((value >> 8) & 0xFFu);
  p[2] = (uint8_t)((value >> 16) & 0xFFu);
  p[3] = (uint8_t)((value >> 24) & 0xFFu);
}

/* A frame with a version of its own, so that the reader can be shown a frame
 * of another version.  The checksum is good unless `damage` says otherwise. */
static size_t make_versioned_frame(uint8_t *out, size_t cap, uint8_t version,
                                   uint8_t type, const uint8_t *payload, uint32_t payload_len,
                                   int damage)
{
  size_t len = LP_FRAME_OVERHEAD + payload_len;

  if (cap < len) {
    return 0;
  }
  memcpy(out, "LPW1", 4);
  out[4] = version;
  out[5] = type;
  out[6] = 0;
  out[7] = 0;
  write_u32(out + 8, payload_len);
  if (payload_len > 0u) {
    memcpy(out + LP_HEADER_SIZE, payload, payload_len);
  }
  write_u32(out + LP_HEADER_SIZE + payload_len, lp_crc32(out, LP_HEADER_SIZE + payload_len));
  if (damage) {
    out[LP_HEADER_SIZE] ^= 0x40; /* the payload no longer matches the checksum */
  }
  return len;
}

static void test_stream_reports_nothing_without_a_magic(void)
{
  uint8_t garbage[18];
  uint8_t raw[64];
  size_t len = 0;
  uint8_t stream_buf[256];
  collector_t seen;
  lp_stream_t parser;

  memset(garbage, 0x5a, sizeof garbage);
  CHECK_STATUS(lp_frame_encode(LP_T_JOB_START, 0, (const uint8_t *)"\x07\x00\x00\x00", 4,
                               raw, sizeof raw, &len), LP_OK);

  memset(&seen, 0, sizeof seen);
  lp_stream_init(&parser, stream_buf, sizeof stream_buf, LP_DIR_ANY);
  parser.on_frame = collect_frame;
  parser.on_error = collect_error;
  parser.user = &seen;

  /* no magic in the rest: nothing is reported, the last three bytes are kept */
  CHECK_STATUS(feed(&parser, garbage, sizeof garbage), LP_OK);
  CHECK_INT(seen.error_count, 0);
  CHECK_INT(seen.count, 0);
  CHECK_INT(lp_stream_buffered(&parser), 3);

  /* the magic that comes after them is reported once, with the bytes that
     were skipped before it */
  CHECK_STATUS(feed(&parser, raw, len), LP_OK);
  CHECK_INT(seen.error_count, 1);
  if (seen.error_count == 1) {
    CHECK_INT(seen.errors[0], LP_ERR_MAGIC);
    CHECK_INT(seen.error_offsets[0], sizeof garbage - 3u);
  }
  CHECK_INT(seen.count, 1);
  if (seen.count == 1) {
    CHECK_INT(seen.types[0], LP_T_JOB_START);
    CHECK_INT(seen.offsets[0], sizeof garbage);
  }
}

static void test_stream_reports_a_wrong_version_before_the_checksum(void)
{
  uint8_t versioned[64];
  uint8_t next[64];
  uint8_t stream_buf[256];
  size_t len_versioned;
  size_t len_next = 0;
  collector_t seen;
  lp_stream_t parser;
  const uint8_t payload[4] = { 0x07, 0x00, 0x00, 0x00 };

  /* a frame of version 2 with a good checksum, then a frame of version 1 */
  len_versioned = make_versioned_frame(versioned, sizeof versioned, 2, LP_T_JOB_START,
                                        payload, sizeof payload, 0);
  CHECK_STATUS(lp_frame_encode(LP_T_JOB_END, 0, payload, sizeof payload, next, sizeof next,
                               &len_next), LP_OK);

  memset(&seen, 0, sizeof seen);
  lp_stream_init(&parser, stream_buf, sizeof stream_buf, LP_DIR_ANY);
  parser.on_frame = collect_frame;
  parser.on_error = collect_error;
  parser.user = &seen;
  CHECK_STATUS(feed(&parser, versioned, len_versioned), LP_OK);
  CHECK_STATUS(feed(&parser, next, len_next), LP_OK);

  /* one report for the refused frame, and the version error comes first */
  CHECK_INT(seen.error_count, 1);
  if (seen.error_count == 1) {
    CHECK_INT(seen.errors[0], LP_ERR_VERSION);
  }
  /* the whole frame was skipped, so the frame that follows is at its place */
  CHECK_INT(seen.count, 1);
  if (seen.count == 1) {
    CHECK_INT(seen.types[0], LP_T_JOB_END);
    CHECK_INT(seen.offsets[0], len_versioned);
  }
}

static void test_stream_drops_one_byte_after_a_wrong_version(void)
{
  uint8_t versioned[64];
  uint8_t next[64];
  uint8_t stream_buf[256];
  size_t len_versioned;
  size_t len_next = 0;
  collector_t seen;
  lp_stream_t parser;
  const uint8_t payload[4] = { 0x07, 0x00, 0x00, 0x00 };
  const uint8_t magic_in_payload[8] = { 'L', 'P', 'W', '1', 0x01, 0x01, 0x00, 0x00 };

  /* a frame of version 2 whose checksum does not match: the length cannot be
     trusted, so one byte is dropped and the next magic is searched */
  len_versioned = make_versioned_frame(versioned, sizeof versioned, 2, LP_T_JOB_START,
                                        magic_in_payload, sizeof magic_in_payload, 1);
  CHECK_STATUS(lp_frame_encode(LP_T_JOB_END, 0, payload, sizeof payload, next, sizeof next,
                               &len_next), LP_OK);

  memset(&seen, 0, sizeof seen);
  lp_stream_init(&parser, stream_buf, sizeof stream_buf, LP_DIR_ANY);
  parser.on_frame = collect_frame;
  parser.on_error = collect_error;
  parser.user = &seen;
  CHECK_STATUS(feed(&parser, versioned, len_versioned), LP_OK);
  CHECK_STATUS(feed(&parser, next, len_next), LP_OK);

  /* the version is reported, and the magic inside the payload is looked at,
     so the frame it starts is refused as well */
  CHECK(seen.error_count >= 1);
  if (seen.error_count >= 1) {
    CHECK_INT(seen.errors[0], LP_ERR_VERSION);
  }
  /* the frame that follows is still found */
  CHECK(seen.count >= 1);
  if (seen.count >= 1) {
    CHECK_INT(seen.types[seen.count - 1u], LP_T_JOB_END);
  }
}

static void test_body_fields_refuse_a_payload_that_does_not_match(void)
{
  uint8_t body[32];
  lp_field_t fields[16];

  memset(body, 0, sizeof body);

  /* a payload that does not match the layout of its type */
  CHECK(lp_body_fields(LP_T_PAGE, body, 19, fields, 16) < 0);
  CHECK(lp_body_fields(LP_T_SWATH, body, 19, fields, 16) < 0);
  CHECK(lp_body_fields(LP_T_JOB_START, body, 3, fields, 16) < 0);
  CHECK(lp_body_fields(LP_T_JOB_END, body, 3, fields, 16) < 0);
  CHECK(lp_body_fields(LP_T_COMMIT, body, 3, fields, 16) < 0);
  CHECK(lp_body_fields(LP_T_CANCEL, body, 3, fields, 16) < 0);
  CHECK(lp_body_fields(LP_T_DATA_ACK, body, 3, fields, 16) < 0);
  CHECK(lp_body_fields(LP_T_STATE, body, 19, fields, 16) < 0);
  CHECK(lp_body_fields(LP_T_PROGRESS, body, 19, fields, 16) < 0);
  CHECK(lp_body_fields(LP_T_ERROR, body, 7, fields, 16) < 0);
  CHECK(lp_body_fields(LP_T_DEBUG, body, 0, fields, 16) < 0);

  /* a swath whose raster does not match its header */
  body[12] = 1; /* rows */
  body[16] = 1; /* plane_count */
  body[18] = 1; /* row_bytes */
  CHECK(lp_body_fields(LP_T_SWATH, body, 20, fields, 16) < 0);

  /* the buffer for the fields must be big enough */
  memset(body, 0, sizeof body);
  CHECK_INT(lp_body_fields(LP_T_PAGE, body, 20, fields, 2), LP_ERR_BUFFER);

  /* a status that is not one of ours */
  CHECK_STR(lp_status_name((lp_status_t)-99), "unknown error");
}

static void test_stream_refuses_an_unknown_type(void)
{
  uint8_t raw[64];
  uint8_t next[64];
  size_t len = 0;
  size_t len_next = 0;
  uint8_t stream_buf[256];
  collector_t seen;
  lp_stream_t parser;

  /* a frame of a type the printer does not know, then a frame it does */
  CHECK_STATUS(lp_frame_encode(0xEE, 0, (const uint8_t *)"\x07\x00\x00\x00", 4,
                               raw, sizeof raw, &len), LP_OK);
  CHECK_STATUS(lp_frame_encode(LP_T_JOB_END, 0, (const uint8_t *)"\x07\x00\x00\x00", 4,
                               next, sizeof next, &len_next), LP_OK);

  memset(&seen, 0, sizeof seen);
  lp_stream_init(&parser, stream_buf, sizeof stream_buf, LP_DIR_ANY);
  parser.on_frame = collect_frame;
  parser.on_error = collect_error;
  parser.user = &seen;
  CHECK_STATUS(feed(&parser, raw, len), LP_OK);
  CHECK_STATUS(feed(&parser, next, len_next), LP_OK);

  /* the frame is refused and reported once */
  CHECK_INT(seen.error_count, 1);
  if (seen.error_count == 1) {
    CHECK_INT(seen.errors[0], LP_ERR_TYPE);
    CHECK_INT(seen.error_offsets[0], 0);
  }
  /* it is skipped whole, so the frame that follows is at its place */
  CHECK_INT(seen.count, 1);
  if (seen.count == 1) {
    CHECK_INT(seen.types[0], LP_T_JOB_END);
    CHECK_INT(seen.offsets[0], len);
  }
}

static void test_the_names_of_the_protocol(void)
{
  CHECK_STR(lp_type_name(LP_T_HELLO), "HELLO");
  CHECK_STR(lp_type_name(LP_T_DATA_ACK), "DATA_ACK");
  CHECK(lp_type_name(0xEE) == NULL);

  CHECK_STR(lp_error_name(LP_E_CRC), "CRC");
  CHECK_STR(lp_error_name(LP_E_JAM), "JAM");
  CHECK_STR(lp_error_name(LP_E_IO), "IO");
  CHECK(lp_error_name(0) == NULL);
  CHECK(lp_error_name(18) == NULL);

  CHECK_STR(lp_status_name(LP_OK), "ok");
  CHECK_STR(lp_status_name(LP_ERR_TRUNCATED), "truncated");
  CHECK_STR(lp_status_name(LP_ERR_MAGIC), "bad magic");
  CHECK_STR(lp_status_name(LP_ERR_VERSION), "bad version");
  CHECK_STR(lp_status_name(LP_ERR_CRC), "bad checksum");
  CHECK_STR(lp_status_name(LP_ERR_OVERSIZE), "oversize");
  CHECK_STR(lp_status_name(LP_ERR_TYPE), "unknown type");
  CHECK_STR(lp_status_name(LP_ERR_DIRECTION), "wrong direction");
  CHECK_STR(lp_status_name(LP_ERR_PAYLOAD), "bad payload");
  CHECK_STR(lp_status_name(LP_ERR_BUFFER), "buffer too small");
  CHECK_STR(lp_status_name(LP_ERR_RANGE), "out of range");

  /* the status of a refusal is the error code the printer sends */
  CHECK_INT(lp_status_error_code(LP_ERR_CRC), LP_E_CRC);
  CHECK_INT(lp_status_error_code(LP_ERR_TYPE), LP_E_UNSUPPORTED);
  CHECK_INT(lp_status_error_code(LP_ERR_OVERSIZE), LP_E_OVERFLOW);
  CHECK_INT(lp_status_error_code(LP_ERR_MAGIC), LP_E_PROTOCOL);
  CHECK_INT(lp_status_error_code(LP_ERR_DIRECTION), LP_E_PROTOCOL);
  CHECK_INT(lp_status_error_code(LP_ERR_VERSION), LP_E_PROTOCOL);
  CHECK_INT(lp_status_error_code(LP_ERR_PAYLOAD), LP_E_PROTOCOL);
  CHECK_INT(lp_status_error_code(LP_ERR_BUFFER), LP_E_PROTOCOL);
  CHECK_INT(lp_status_error_code(LP_ERR_TRUNCATED), LP_E_PROTOCOL);
  CHECK_INT(lp_status_error_code(LP_ERR_RANGE), LP_E_PROTOCOL);
}

static void test_stream_refuses_a_feed_without_a_place_for_the_count(void)
{
  uint8_t raw[64];
  size_t len = 0;
  uint8_t stream_buf[256];
  collector_t seen;
  lp_stream_t parser;
  size_t consumed = 0;

  CHECK_STATUS(lp_frame_encode(LP_T_JOB_START, 0, (const uint8_t *)"\x07\x00\x00\x00", 4,
                               raw, sizeof raw, &len), LP_OK);
  memset(&seen, 0, sizeof seen);
  lp_stream_init(&parser, stream_buf, sizeof stream_buf, LP_DIR_ANY);
  parser.on_frame = collect_frame;
  parser.on_error = collect_error;
  parser.user = &seen;

  /* a caller that cannot learn how many bytes were taken cannot feed the
     rest of them: the feed is refused and nothing is fed */
  CHECK_STATUS(lp_stream_feed(&parser, raw, len, NULL), LP_ERR_RANGE);
  CHECK_INT(seen.count, 0);
  CHECK_INT(seen.error_count, 0);
  CHECK_INT(lp_stream_buffered(&parser), 0);

  /* the same bytes with a place for the count are read */
  CHECK_STATUS(lp_stream_feed(&parser, raw, len, &consumed), LP_OK);
  CHECK_INT(consumed, len);
  CHECK_INT(seen.count, 1);
  if (seen.count == 1) {
    CHECK_INT(seen.types[0], LP_T_JOB_START);
    CHECK_INT(seen.offsets[0], 0);
  }
}

static void test_stream_never_loses_bytes(void)
{
  uint8_t a[64];
  uint8_t b[64];
  size_t len_a = 0;
  size_t len_b = 0;
  uint8_t chunk[128];
  uint8_t stream_buf[32]; /* room for one frame and a half */
  collector_t seen;
  lp_stream_t parser;
  size_t fed = 0;
  size_t total = 0;

  CHECK_STATUS(lp_frame_encode(LP_T_JOB_START, 0, (const uint8_t *)"\x07\x00\x00\x00", 4,
                               a, sizeof a, &len_a), LP_OK);
  CHECK_STATUS(lp_frame_encode(LP_T_JOB_END, 0, (const uint8_t *)"\x07\x00\x00\x00", 4,
                               b, sizeof b, &len_b), LP_OK);
  memcpy(chunk, a, len_a);
  memcpy(chunk + len_a, b, len_b);

  memset(&seen, 0, sizeof seen);
  lp_stream_init(&parser, stream_buf, sizeof stream_buf, LP_DIR_ANY);
  parser.on_frame = collect_frame;
  parser.on_error = collect_error;
  parser.user = &seen;

  /* the chunk does not fit in the buffer: the parser takes what it can and
     the rest stays with us, so no byte of the stream is lost */
  while (fed < len_a + len_b) {
    size_t consumed = 0;
    CHECK_STATUS(lp_stream_feed(&parser, chunk + fed, len_a + len_b - fed, &consumed), LP_OK);
    CHECK(consumed <= len_a + len_b - fed);
    if (consumed == 0u) {
      break; /* the buffer is full and the parser is waiting for the room */
    }
    fed += consumed;
    total += consumed;
  }
  CHECK_INT(total, len_a + len_b);
  CHECK_INT(fed, len_a + len_b);
  CHECK_INT(seen.count, 2);
  if (seen.count == 2) {
    CHECK_INT(seen.types[0], LP_T_JOB_START);
    CHECK_INT(seen.types[1], LP_T_JOB_END);
  }
}

static void test_stream_counts_the_places_in_the_stream(void)
{
  uint8_t raw[64];
  size_t len = 0;
  uint8_t garbage[19];
  uint8_t whole[128];
  size_t whole_len = 0;
  uint8_t stream_buf[256];
  collector_t seen;
  lp_stream_t parser;
  size_t i;

  memset(garbage, 0x5a, sizeof garbage);
  CHECK_STATUS(lp_frame_encode(LP_T_JOB_START, 0, (const uint8_t *)"\x07\x00\x00\x00", 4,
                               raw, sizeof raw, &len), LP_OK);
  memcpy(whole, garbage, sizeof garbage);
  memcpy(whole + sizeof garbage, raw, len);
  whole_len = sizeof garbage + len;

  memset(&seen, 0, sizeof seen);
  lp_stream_init(&parser, stream_buf, sizeof stream_buf, LP_DIR_ANY);
  parser.on_frame = collect_frame;
  parser.on_error = collect_error;
  parser.user = &seen;

  /* the stream is fed in pieces: the places it reports must not depend on
     the sizes of the feeds.  Only the bytes that were written are fed: the
     rest of the buffer is not part of the stream. */
  for (i = 0; i < whole_len; i += 7u) {
    size_t chunk = (whole_len - i < 7u) ? whole_len - i : 7u;
    CHECK_STATUS(feed(&parser, whole + i, chunk), LP_OK);
  }
  if (seen.count != 1u) {
    print_frames(&seen);
  }
  CHECK_INT(seen.count, 1);
  if (seen.count == 1) {
    CHECK_INT(seen.types[0], LP_T_JOB_START);
    CHECK_INT(seen.offsets[0], sizeof garbage);
  }
  /* the damage is in the garbage, where the bytes were skipped */
  CHECK(seen.error_count > 0);
  if (seen.error_count > 0) {
    CHECK(seen.error_offsets[0] < sizeof garbage);
  }
}

static void test_stream_says_when_the_buffer_is_too_small(void)
{
  uint8_t raw[64];
  size_t len = 0;
  uint8_t stream_buf[16]; /* too small for the frame */
  collector_t seen;
  lp_stream_t parser;
  size_t consumed = 0;

  CHECK_STATUS(lp_frame_encode(LP_T_JOB_START, 0, (const uint8_t *)"\x07\x00\x00\x00", 4,
                               raw, sizeof raw, &len), LP_OK);
  memset(&seen, 0, sizeof seen);
  lp_stream_init(&parser, stream_buf, sizeof stream_buf, LP_DIR_ANY);
  parser.on_frame = collect_frame;
  parser.on_error = collect_error;
  parser.user = &seen;

  /* the feed takes what fits and is not refused */
  CHECK_STATUS(lp_stream_feed(&parser, raw, len, &consumed), LP_OK);
  CHECK_INT(consumed, sizeof stream_buf);
  CHECK_INT(seen.count, 0);
  CHECK(seen.error_count > 0);
  CHECK_INT(seen.errors[0], LP_ERR_BUFFER);
}

int main(void)
{
  test_crc();
  test_frame_layout();
  test_flags_are_little_endian();
  test_round_trip_every_type();
  test_crc_mismatch_is_reported();
  test_bad_magic_and_version();
  test_truncated_frame_is_flagged();
  test_empty_payload_frame_is_legal();
  test_payload_limit_is_enforced();
  test_known_types_and_directions();
  test_page_layout();
  test_swath_layout();
  test_swath_keeps_the_row_bytes_of_the_caller();
  test_byte_counts_are_made_in_64_bits();
  test_job_frames();
  test_state_layout();
  test_progress_layout();
  test_error_layout();
  test_debug_layout();
  test_hello_layout();
  test_wrong_payload_size_is_rejected();
  test_body_fields();
  test_body_fields_refuse_a_payload_that_does_not_match();
  test_pack_row();
  test_row_bytes();
  test_stream_splits_and_resyncs();
  test_stream_waits_for_a_complete_frame();
  test_stream_skips_a_damaged_frame();
  test_stream_reports_oversize_and_bad_magic();
  test_stream_refuses_the_wrong_direction();
  test_stream_refuses_an_unknown_type();
  test_stream_refuses_a_feed_without_a_place_for_the_count();
  test_the_names_of_the_protocol();
  test_stream_reports_nothing_without_a_magic();
  test_stream_reports_a_wrong_version_before_the_checksum();
  test_stream_drops_one_byte_after_a_wrong_version();
  test_stream_never_loses_bytes();
  test_stream_counts_the_places_in_the_stream();
  test_stream_says_when_the_buffer_is_too_small();
  return lp_test_report("test_lpw1");
}
