/* SPDX-License-Identifier: GPL-3.0-or-later
 *
 * LPW-1, the librejet wire protocol, in C11.  See include/lpw1.h.
 *
 * The layout of every frame and payload here is the one protocol/lpw1.py
 * defines; the comments point at the reference so the two can be compared.
 */
#include "lpw1.h"

#include <string.h>

/* ---- little-endian helpers ------------------------------------------------ */

static void put_u16(uint8_t *p, uint16_t v)
{
  p[0] = (uint8_t)(v & 0xFFu);
  p[1] = (uint8_t)((v >> 8) & 0xFFu);
}

static void put_u32(uint8_t *p, uint32_t v)
{
  p[0] = (uint8_t)(v & 0xFFu);
  p[1] = (uint8_t)((v >> 8) & 0xFFu);
  p[2] = (uint8_t)((v >> 16) & 0xFFu);
  p[3] = (uint8_t)((v >> 24) & 0xFFu);
}

static uint16_t get_u16(const uint8_t *p)
{
  return (uint16_t)((uint16_t)p[0] | ((uint16_t)p[1] << 8));
}

static uint32_t get_u32(const uint8_t *p)
{
  return (uint32_t)p[0] | ((uint32_t)p[1] << 8) | ((uint32_t)p[2] << 16) | ((uint32_t)p[3] << 24);
}

/* ---- CRC-32 --------------------------------------------------------------- */

/* The nibble table of the reflected CRC-32 polynomial 0xEDB88320.  This is
 * the checksum zlib computes, which is what the reference codec uses. */
static const uint32_t crc_nibble[16] = {
  0x00000000u, 0x1DB71064u, 0x3B6E20C8u, 0x26D930ACu,
  0x76DC4190u, 0x6B6B51F4u, 0x4DB26158u, 0x5005713Cu,
  0xEDB88320u, 0xF00F9344u, 0xD6D6A3E8u, 0xCB61B38Cu,
  0x9B64C2B0u, 0x86D3D2D4u, 0xA00AE278u, 0xBDBDF21Cu
};

uint32_t lp_crc32(const uint8_t *data, size_t len)
{
  uint32_t crc = 0xFFFFFFFFu;
  size_t i;

  if (data == NULL) {
    return 0u;
  }
  for (i = 0; i < len; i++) {
    crc ^= (uint32_t)data[i];
    crc = (crc >> 4) ^ crc_nibble[crc & 0x0Fu];
    crc = (crc >> 4) ^ crc_nibble[crc & 0x0Fu];
  }
  return crc ^ 0xFFFFFFFFu;
}

/* ---- the tables of the protocol ------------------------------------------- */

static const uint8_t known_types[] = {
  LP_T_HELLO, LP_T_PAGE, LP_T_SWATH, LP_T_JOB_START, LP_T_JOB_END, LP_T_COMMIT,
  LP_T_CANCEL, LP_T_STATE, LP_T_PROGRESS, LP_T_ERROR, LP_T_DATA_ACK, LP_T_DEBUG
};

static const uint8_t host_to_printer[] = {
  LP_T_HELLO, LP_T_PAGE, LP_T_SWATH, LP_T_JOB_START, LP_T_JOB_END, LP_T_COMMIT,
  LP_T_CANCEL, LP_T_DEBUG
};

static const uint8_t printer_to_host[] = {
  LP_T_HELLO, LP_T_STATE, LP_T_PROGRESS, LP_T_ERROR, LP_T_DATA_ACK, LP_T_DEBUG
};

static const char *const error_names[] = {
  NULL, "CRC", "PROTOCOL", "BUSY", "NO_MEDIA", "JAM", "COVER_OPEN", "UNSUPPORTED",
  "OVERFLOW", "TRANSPORT", "SENSOR", "HEAD", "MOTOR", "TEMP", "HW", "MEMORY",
  "FUSER", "IO"
};

static int in_table(const uint8_t *table, size_t count, uint8_t type)
{
  size_t i;
  for (i = 0; i < count; i++) {
    if (table[i] == type) {
      return 1;
    }
  }
  return 0;
}

int lp_type_is_known(uint8_t type)
{
  return in_table(known_types, sizeof known_types / sizeof known_types[0], type);
}

int lp_type_allowed(uint8_t type, lp_direction_t dir)
{
  if (!lp_type_is_known(type)) {
    return 0;
  }
  switch (dir) {
    case LP_DIR_ANY:
      return 1;
    case LP_DIR_HOST_TO_PRINTER:
      return in_table(host_to_printer, sizeof host_to_printer / sizeof host_to_printer[0], type);
    case LP_DIR_PRINTER_TO_HOST:
      return in_table(printer_to_host, sizeof printer_to_host / sizeof printer_to_host[0], type);
    default:
      return 0;
  }
}

const char *lp_type_name(uint8_t type)
{
  switch (type) {
    case LP_T_HELLO:     return "HELLO";
    case LP_T_PAGE:      return "PAGE";
    case LP_T_SWATH:     return "SWATH";
    case LP_T_JOB_START: return "JOB_START";
    case LP_T_JOB_END:   return "JOB_END";
    case LP_T_COMMIT:    return "COMMIT";
    case LP_T_CANCEL:    return "CANCEL";
    case LP_T_STATE:     return "STATE";
    case LP_T_PROGRESS:  return "PROGRESS";
    case LP_T_ERROR:     return "ERROR";
    case LP_T_DATA_ACK:  return "DATA_ACK";
    case LP_T_DEBUG:     return "DEBUG";
    default:             return NULL;
  }
}

const char *lp_error_name(uint16_t code)
{
  if (code < sizeof error_names / sizeof error_names[0]) {
    return error_names[code];
  }
  return NULL;
}

const char *lp_status_name(lp_status_t status)
{
  switch (status) {
    case LP_OK:            return "ok";
    case LP_ERR_TRUNCATED: return "truncated";
    case LP_ERR_MAGIC:     return "bad magic";
    case LP_ERR_VERSION:   return "bad version";
    case LP_ERR_CRC:       return "bad checksum";
    case LP_ERR_OVERSIZE:  return "oversize";
    case LP_ERR_TYPE:      return "unknown type";
    case LP_ERR_DIRECTION: return "wrong direction";
    case LP_ERR_PAYLOAD:   return "bad payload";
    case LP_ERR_BUFFER:    return "buffer too small";
    case LP_ERR_RANGE:     return "out of range";
    default:               return "unknown error";
  }
}

uint16_t lp_status_error_code(lp_status_t status)
{
  switch (status) {
    case LP_ERR_CRC:      return LP_E_CRC;
    case LP_ERR_TYPE:     return LP_E_UNSUPPORTED;
    case LP_ERR_OVERSIZE: return LP_E_OVERFLOW;
    default:              return LP_E_PROTOCOL;
  }
}

/* ---- raster helpers -------------------------------------------------------- */

uint32_t lp_row_bytes(uint32_t width_px)
{
  /* the count is made in 64 bits: a width of 0xffffffff must not wrap */
  return (uint32_t)(((uint64_t)width_px * (uint64_t)LP_BITS_PER_PIXEL + 7u) / 8u);
}

uint64_t lp_swath_data_bytes(uint32_t rows, uint32_t plane_count, uint32_t width_px)
{
  /* the count is made in 64 bits: three large numbers multiplied must not wrap */
  return (uint64_t)rows * (uint64_t)plane_count * (uint64_t)lp_row_bytes(width_px);
}

lp_status_t lp_pack_row(const uint8_t *bits, size_t count, uint8_t *out, size_t cap, size_t *out_len)
{
  size_t need = (count + 7u) / 8u;
  size_t i;

  if (bits == NULL || out == NULL || out_len == NULL) {
    return LP_ERR_RANGE;
  }
  if (cap < need) {
    return LP_ERR_BUFFER;
  }
  memset(out, 0, need);
  for (i = 0; i < count; i++) {
    if (bits[i]) {
      out[i >> 3] |= (uint8_t)(0x80u >> (i & 7u));
    }
  }
  *out_len = need;
  return LP_OK;
}

lp_status_t lp_unpack_row(const uint8_t *data, size_t count, uint8_t *bits, size_t cap)
{
  size_t i;

  if (data == NULL || bits == NULL) {
    return LP_ERR_RANGE;
  }
  if (cap < count) {
    return LP_ERR_BUFFER;
  }
  for (i = 0; i < count; i++) {
    bits[i] = (uint8_t)((data[i >> 3] >> (7u - (i & 7u))) & 1u);
  }
  return LP_OK;
}

/* ---- headers and frames ---------------------------------------------------- */

static const uint8_t lp_magic[4] = { 'L', 'P', 'W', '1' };

lp_status_t lp_header_encode(uint8_t type, uint16_t flags, uint32_t length, uint8_t out[LP_HEADER_SIZE])
{
  if (out == NULL) {
    return LP_ERR_RANGE;
  }
  memcpy(out, lp_magic, sizeof lp_magic);
  out[4] = (uint8_t)LP_VERSION;
  out[5] = type;
  put_u16(out + 6, flags);
  put_u32(out + 8, length);
  return LP_OK;
}

lp_status_t lp_header_decode(const uint8_t *buf, size_t len, lp_header_t *out)
{
  if (buf == NULL || out == NULL) {
    return LP_ERR_RANGE;
  }
  if (len < LP_HEADER_SIZE) {
    return LP_ERR_TRUNCATED;
  }
  memcpy(out->magic, buf, sizeof out->magic);
  out->version = buf[4];
  out->type = buf[5];
  out->flags = get_u16(buf + 6);
  out->length = get_u32(buf + 8);
  return LP_OK;
}

lp_status_t lp_frame_encode(uint8_t type, uint16_t flags,
                             const uint8_t *payload, uint32_t payload_len,
                             uint8_t *out, size_t cap, size_t *out_len)
{
  size_t need;

  if (out == NULL || out_len == NULL) {
    return LP_ERR_RANGE;
  }
  if (payload_len > LP_MAX_PAYLOAD) {
    return LP_ERR_OVERSIZE;
  }
  if (payload == NULL && payload_len > 0u) {
    return LP_ERR_RANGE;
  }
  need = LP_FRAME_OVERHEAD + (size_t)payload_len;
  if (cap < need) {
    return LP_ERR_BUFFER;
  }
  lp_header_encode(type, flags, payload_len, out);
  if (payload_len > 0u) {
    memcpy(out + LP_HEADER_SIZE, payload, payload_len);
  }
  put_u32(out + LP_HEADER_SIZE + payload_len, lp_crc32(out, LP_HEADER_SIZE + (size_t)payload_len));
  *out_len = need;
  return LP_OK;
}

lp_status_t lp_frame_decode(const uint8_t *buf, size_t len, lp_direction_t dir,
                             lp_frame_t *out, size_t *consumed)
{
  lp_header_t header;
  size_t frame_len;
  uint32_t want;

  if (buf == NULL || out == NULL || consumed == NULL) {
    return LP_ERR_RANGE;
  }
  *consumed = 0;
  if (len < LP_HEADER_SIZE) {
    return LP_ERR_TRUNCATED;
  }
  if (memcmp(buf, lp_magic, sizeof lp_magic) != 0) {
    return LP_ERR_MAGIC;
  }
  lp_header_decode(buf, len, &header);
  if (header.version != LP_VERSION) {
    return LP_ERR_VERSION;
  }
  if (header.length > LP_MAX_PAYLOAD) {
    return LP_ERR_OVERSIZE;
  }
  frame_len = LP_FRAME_OVERHEAD + (size_t)header.length;
  if (len < frame_len) {
    return LP_ERR_TRUNCATED;
  }
  want = get_u32(buf + LP_HEADER_SIZE + header.length);
  if (want != lp_crc32(buf, LP_HEADER_SIZE + (size_t)header.length)) {
    return LP_ERR_CRC;
  }
  if (!lp_type_is_known(header.type)) {
    return LP_ERR_TYPE;
  }
  if (!lp_type_allowed(header.type, dir)) {
    return LP_ERR_DIRECTION;
  }
  out->type = header.type;
  out->flags = header.flags;
  out->length = header.length;
  out->payload = (header.length > 0u) ? buf + LP_HEADER_SIZE : NULL;
  *consumed = frame_len;
  return LP_OK;
}

/* ---- payload codecs --------------------------------------------------------- */

lp_status_t lp_page_encode(const lp_page_t *page, uint8_t out[LP_PAGE_PAYLOAD_SIZE])
{
  if (page == NULL || out == NULL) {
    return LP_ERR_RANGE;
  }
  put_u32(out + 0, page->job_id);
  put_u32(out + 4, page->page_no);
  out[8] = page->side;
  out[9] = page->tray;
  out[10] = page->plane_set;
  out[11] = page->reserved;
  put_u16(out + 12, page->width_px);
  put_u16(out + 14, page->height_px);
  put_u16(out + 16, page->plane_count);
  put_u16(out + 18, page->reserved2);
  return LP_OK;
}

lp_status_t lp_page_decode(const uint8_t *payload, size_t len, lp_page_t *out)
{
  if (out == NULL) {
    return LP_ERR_RANGE;
  }
  if (payload == NULL) {
    return LP_ERR_PAYLOAD;
  }
  if (len != LP_PAGE_PAYLOAD_SIZE) {
    return LP_ERR_PAYLOAD;
  }
  out->job_id = get_u32(payload + 0);
  out->page_no = get_u32(payload + 4);
  out->side = payload[8];
  out->tray = payload[9];
  out->plane_set = payload[10];
  out->reserved = payload[11];
  out->width_px = get_u16(payload + 12);
  out->height_px = get_u16(payload + 14);
  out->plane_count = get_u16(payload + 16);
  out->reserved2 = get_u16(payload + 18);
  return LP_OK;
}

lp_status_t lp_swath_encode(const lp_swath_t *swath, uint8_t *out, size_t cap, size_t *out_len)
{
  size_t need;

  if (swath == NULL || out == NULL || out_len == NULL) {
    return LP_ERR_RANGE;
  }
  if (swath->data == NULL && swath->data_len > 0u) {
    return LP_ERR_RANGE;
  }
  need = LP_SWATH_HEADER_SIZE + (size_t)swath->data_len;
  if (cap < need) {
    return LP_ERR_BUFFER;
  }
  put_u32(out + 0, swath->job_id);
  put_u32(out + 4, swath->page_no);
  put_u32(out + 8, swath->row);
  put_u16(out + 12, swath->rows);
  put_u16(out + 14, swath->width_px);
  put_u16(out + 16, swath->plane_count);
  /* the row bytes are what the caller passed: the reference computes them
     from the width only when the caller does not pass them, and a caller
     that passes 0 passes 0 */
  put_u16(out + 18, swath->row_bytes);
  if (swath->data_len > 0u) {
    memcpy(out + LP_SWATH_HEADER_SIZE, swath->data, swath->data_len);
  }
  *out_len = need;
  return LP_OK;
}

lp_status_t lp_swath_decode(const uint8_t *payload, size_t len, lp_swath_t *out)
{
  uint64_t expected;

  if (out == NULL) {
    return LP_ERR_RANGE;
  }
  if (payload == NULL) {
    return LP_ERR_PAYLOAD;
  }
  if (len < LP_SWATH_HEADER_SIZE) {
    return LP_ERR_PAYLOAD;
  }
  out->job_id = get_u32(payload + 0);
  out->page_no = get_u32(payload + 4);
  out->row = get_u32(payload + 8);
  out->rows = get_u16(payload + 12);
  out->width_px = get_u16(payload + 14);
  out->plane_count = get_u16(payload + 16);
  out->row_bytes = get_u16(payload + 18);
  out->data = (len > LP_SWATH_HEADER_SIZE) ? payload + LP_SWATH_HEADER_SIZE : NULL;
  out->data_len = (uint32_t)(len - LP_SWATH_HEADER_SIZE);
  expected = (uint64_t)out->rows * (uint64_t)out->plane_count * (uint64_t)out->row_bytes;
  if ((uint64_t)out->data_len != expected) {
    return LP_ERR_PAYLOAD;
  }
  return LP_OK;
}

lp_status_t lp_job_encode(const lp_job_t *job, uint8_t out[LP_JOB_PAYLOAD_SIZE])
{
  if (job == NULL || out == NULL) {
    return LP_ERR_RANGE;
  }
  put_u32(out, job->job_id);
  return LP_OK;
}

lp_status_t lp_job_decode(const uint8_t *payload, size_t len, lp_job_t *out)
{
  if (out == NULL) {
    return LP_ERR_RANGE;
  }
  if (payload == NULL) {
    return LP_ERR_PAYLOAD;
  }
  if (len != LP_JOB_PAYLOAD_SIZE) {
    return LP_ERR_PAYLOAD;
  }
  out->job_id = get_u32(payload);
  return LP_OK;
}

lp_status_t lp_state_encode(const lp_state_t *state, uint8_t out[LP_STATE_PAYLOAD_SIZE])
{
  if (state == NULL || out == NULL) {
    return LP_ERR_RANGE;
  }
  out[0] = state->state;
  out[1] = state->tray;
  out[2] = state->media;
  out[3] = state->duplex;
  out[4] = state->media_present;
  out[5] = state->cover_open;
  out[6] = state->committed;
  out[7] = state->reserved;
  put_u32(out + 8, state->job_id);
  put_u32(out + 12, state->pages_completed);
  put_u32(out + 16, state->error_code);
  return LP_OK;
}

lp_status_t lp_state_decode(const uint8_t *payload, size_t len, lp_state_t *out)
{
  if (out == NULL) {
    return LP_ERR_RANGE;
  }
  if (payload == NULL) {
    return LP_ERR_PAYLOAD;
  }
  if (len != LP_STATE_PAYLOAD_SIZE) {
    return LP_ERR_PAYLOAD;
  }
  out->state = payload[0];
  out->tray = payload[1];
  out->media = payload[2];
  out->duplex = payload[3];
  out->media_present = payload[4];
  out->cover_open = payload[5];
  out->committed = payload[6];
  out->reserved = payload[7];
  out->job_id = get_u32(payload + 8);
  out->pages_completed = get_u32(payload + 12);
  out->error_code = get_u32(payload + 16);
  return LP_OK;
}

lp_status_t lp_progress_encode(const lp_progress_t *progress, uint8_t out[LP_PROGRESS_PAYLOAD_SIZE])
{
  if (progress == NULL || out == NULL) {
    return LP_ERR_RANGE;
  }
  put_u32(out + 0, progress->job_id);
  put_u32(out + 4, progress->page_no);
  put_u32(out + 8, progress->side);
  put_u32(out + 12, progress->rows_done);
  put_u32(out + 16, progress->rows_total);
  return LP_OK;
}

lp_status_t lp_progress_decode(const uint8_t *payload, size_t len, lp_progress_t *out)
{
  if (out == NULL) {
    return LP_ERR_RANGE;
  }
  if (payload == NULL) {
    return LP_ERR_PAYLOAD;
  }
  if (len != LP_PROGRESS_PAYLOAD_SIZE) {
    return LP_ERR_PAYLOAD;
  }
  out->job_id = get_u32(payload + 0);
  out->page_no = get_u32(payload + 4);
  out->side = get_u32(payload + 8);
  out->rows_done = get_u32(payload + 12);
  out->rows_total = get_u32(payload + 16);
  return LP_OK;
}

lp_status_t lp_error_encode(const lp_error_t *error, uint8_t *out, size_t cap, size_t *out_len)
{
  size_t need;

  if (error == NULL || out == NULL || out_len == NULL) {
    return LP_ERR_RANGE;
  }
  if (error->message == NULL && error->message_len > 0u) {
    return LP_ERR_RANGE;
  }
  if (error->message_len > 0xFFFFu) {
    return LP_ERR_RANGE;
  }
  need = LP_ERROR_HEADER_SIZE + (size_t)error->message_len;
  if (cap < need) {
    return LP_ERR_BUFFER;
  }
  put_u32(out + 0, error->job_id);
  put_u16(out + 4, error->code);
  put_u16(out + 6, (uint16_t)error->message_len);
  if (error->message_len > 0u) {
    memcpy(out + LP_ERROR_HEADER_SIZE, error->message, error->message_len);
  }
  *out_len = need;
  return LP_OK;
}

lp_status_t lp_error_decode(const uint8_t *payload, size_t len, lp_error_t *out)
{
  if (out == NULL) {
    return LP_ERR_RANGE;
  }
  if (payload == NULL) {
    return LP_ERR_PAYLOAD;
  }
  if (len < LP_ERROR_HEADER_SIZE) {
    return LP_ERR_PAYLOAD;
  }
  out->job_id = get_u32(payload + 0);
  out->code = get_u16(payload + 4);
  out->message_len = get_u16(payload + 6);
  if ((size_t)out->message_len != len - LP_ERROR_HEADER_SIZE) {
    return LP_ERR_PAYLOAD;
  }
  out->message = (len > LP_ERROR_HEADER_SIZE) ? payload + LP_ERROR_HEADER_SIZE : NULL;
  return LP_OK;
}

lp_status_t lp_debug_encode(const lp_debug_t *debug, uint8_t *out, size_t cap, size_t *out_len)
{
  size_t need;

  if (debug == NULL || out == NULL || out_len == NULL) {
    return LP_ERR_RANGE;
  }
  if (debug->text == NULL && debug->text_len > 0u) {
    return LP_ERR_RANGE;
  }
  need = LP_DEBUG_HEADER_SIZE + (size_t)debug->text_len;
  if (cap < need) {
    return LP_ERR_BUFFER;
  }
  out[0] = debug->channel;
  if (debug->text_len > 0u) {
    memcpy(out + LP_DEBUG_HEADER_SIZE, debug->text, debug->text_len);
  }
  *out_len = need;
  return LP_OK;
}

lp_status_t lp_debug_decode(const uint8_t *payload, size_t len, lp_debug_t *out)
{
  if (out == NULL) {
    return LP_ERR_RANGE;
  }
  if (payload == NULL) {
    return LP_ERR_PAYLOAD;
  }
  if (len < LP_DEBUG_HEADER_SIZE) {
    return LP_ERR_PAYLOAD;
  }
  out->channel = payload[0];
  out->text = (len > LP_DEBUG_HEADER_SIZE) ? payload + LP_DEBUG_HEADER_SIZE : NULL;
  out->text_len = (uint32_t)(len - LP_DEBUG_HEADER_SIZE);
  return LP_OK;
}

lp_status_t lp_hello_encode(const lp_hello_t *hello, uint8_t *out, size_t cap, size_t *out_len)
{
  size_t need;

  if (hello == NULL || out == NULL || out_len == NULL) {
    return LP_ERR_RANGE;
  }
  if (hello->json == NULL && hello->json_len > 0u) {
    return LP_ERR_RANGE;
  }
  need = LP_HELLO_HEADER_SIZE + (size_t)hello->json_len;
  if (cap < need) {
    return LP_ERR_BUFFER;
  }
  put_u32(out, hello->json_len);
  if (hello->json_len > 0u) {
    memcpy(out + LP_HELLO_HEADER_SIZE, hello->json, hello->json_len);
  }
  *out_len = need;
  return LP_OK;
}

lp_status_t lp_hello_decode(const uint8_t *payload, size_t len, lp_hello_t *out)
{
  if (out == NULL) {
    return LP_ERR_RANGE;
  }
  if (payload == NULL) {
    return LP_ERR_PAYLOAD;
  }
  if (len < LP_HELLO_HEADER_SIZE) {
    return LP_ERR_PAYLOAD;
  }
  out->json_len = get_u32(payload);
  if ((size_t)out->json_len != len - LP_HELLO_HEADER_SIZE) {
    return LP_ERR_PAYLOAD;
  }
  out->json = (len > LP_HELLO_HEADER_SIZE) ? payload + LP_HELLO_HEADER_SIZE : NULL;
  return LP_OK;
}

/* ---- the fields of a payload ------------------------------------------------ */

int lp_body_fields(uint8_t type, const uint8_t *payload, size_t payload_len,
                   lp_field_t *out, size_t max)
{
  size_t n = 0;

  if (out == NULL) {
    return (int)LP_ERR_RANGE;
  }
  switch (type) {
    case LP_T_PAGE: {
      lp_page_t page;
      lp_status_t st = lp_page_decode(payload, payload_len, &page);
      if (st != LP_OK) {
        return (int)st;
      }
      if (max < 10u) {
        return (int)LP_ERR_BUFFER;
      }
      out[n++] = (lp_field_t){ "job_id", page.job_id };
      out[n++] = (lp_field_t){ "page_no", page.page_no };
      out[n++] = (lp_field_t){ "side", page.side };
      out[n++] = (lp_field_t){ "tray", page.tray };
      out[n++] = (lp_field_t){ "plane_set", page.plane_set };
      out[n++] = (lp_field_t){ "reserved", page.reserved };
      out[n++] = (lp_field_t){ "width_px", page.width_px };
      out[n++] = (lp_field_t){ "height_px", page.height_px };
      out[n++] = (lp_field_t){ "plane_count", page.plane_count };
      out[n++] = (lp_field_t){ "reserved2", page.reserved2 };
      break;
    }
    case LP_T_SWATH: {
      lp_swath_t swath;
      lp_status_t st = lp_swath_decode(payload, payload_len, &swath);
      if (st != LP_OK) {
        return (int)st;
      }
      if (max < 7u) {
        return (int)LP_ERR_BUFFER;
      }
      out[n++] = (lp_field_t){ "job_id", swath.job_id };
      out[n++] = (lp_field_t){ "page_no", swath.page_no };
      out[n++] = (lp_field_t){ "row", swath.row };
      out[n++] = (lp_field_t){ "rows", swath.rows };
      out[n++] = (lp_field_t){ "width_px", swath.width_px };
      out[n++] = (lp_field_t){ "plane_count", swath.plane_count };
      out[n++] = (lp_field_t){ "row_bytes", swath.row_bytes };
      break;
    }
    case LP_T_JOB_START:
    case LP_T_JOB_END:
    case LP_T_COMMIT:
    case LP_T_CANCEL:
    case LP_T_DATA_ACK: {
      lp_job_t job;
      lp_status_t st = lp_job_decode(payload, payload_len, &job);
      if (st != LP_OK) {
        return (int)st;
      }
      if (max < 1u) {
        return (int)LP_ERR_BUFFER;
      }
      out[n++] = (lp_field_t){ "job_id", job.job_id };
      break;
    }
    case LP_T_STATE: {
      lp_state_t state;
      lp_status_t st = lp_state_decode(payload, payload_len, &state);
      if (st != LP_OK) {
        return (int)st;
      }
      if (max < 11u) {
        return (int)LP_ERR_BUFFER;
      }
      out[n++] = (lp_field_t){ "state", state.state };
      out[n++] = (lp_field_t){ "tray", state.tray };
      out[n++] = (lp_field_t){ "media", state.media };
      out[n++] = (lp_field_t){ "duplex", state.duplex };
      out[n++] = (lp_field_t){ "media_present", state.media_present };
      out[n++] = (lp_field_t){ "cover_open", state.cover_open };
      out[n++] = (lp_field_t){ "committed", state.committed };
      out[n++] = (lp_field_t){ "reserved", state.reserved };
      out[n++] = (lp_field_t){ "job_id", state.job_id };
      out[n++] = (lp_field_t){ "pages_completed", state.pages_completed };
      out[n++] = (lp_field_t){ "error_code", state.error_code };
      break;
    }
    case LP_T_PROGRESS: {
      lp_progress_t progress;
      lp_status_t st = lp_progress_decode(payload, payload_len, &progress);
      if (st != LP_OK) {
        return (int)st;
      }
      if (max < 5u) {
        return (int)LP_ERR_BUFFER;
      }
      out[n++] = (lp_field_t){ "job_id", progress.job_id };
      out[n++] = (lp_field_t){ "page_no", progress.page_no };
      out[n++] = (lp_field_t){ "side", progress.side };
      out[n++] = (lp_field_t){ "rows_done", progress.rows_done };
      out[n++] = (lp_field_t){ "rows_total", progress.rows_total };
      break;
    }
    case LP_T_ERROR: {
      lp_error_t error;
      lp_status_t st = lp_error_decode(payload, payload_len, &error);
      if (st != LP_OK) {
        return (int)st;
      }
      if (max < 2u) {
        return (int)LP_ERR_BUFFER;
      }
      out[n++] = (lp_field_t){ "job_id", error.job_id };
      out[n++] = (lp_field_t){ "code", error.code };
      break;
    }
    case LP_T_DEBUG: {
      lp_debug_t debug;
      lp_status_t st = lp_debug_decode(payload, payload_len, &debug);
      if (st != LP_OK) {
        return (int)st;
      }
      if (max < 1u) {
        return (int)LP_ERR_BUFFER;
      }
      out[n++] = (lp_field_t){ "channel", debug.channel };
      break;
    }
    default:
      /* HELLO carries a capabilities document, not a fixed layout. */
      return 0;
  }
  return (int)n;
}

/* ---- the streaming parser ---------------------------------------------------- */

void lp_stream_init(lp_stream_t *stream, uint8_t *buf, size_t cap, lp_direction_t dir)
{
  if (stream == NULL) {
    return;
  }
  stream->buf = buf;
  stream->cap = cap;
  stream->len = 0;
  stream->pos = 0;
  stream->offset = 0;
  stream->dir = dir;
  stream->on_frame = NULL;
  stream->on_error = NULL;
  stream->user = NULL;
}

size_t lp_stream_buffered(const lp_stream_t *stream)
{
  if (stream == NULL) {
    return 0;
  }
  return stream->len - stream->pos;
}

static void stream_report(lp_stream_t *stream, lp_status_t status, uint64_t offset)
{
  if (stream->on_error != NULL) {
    stream->on_error(stream->user, status, offset);
  }
}

/* The offset of the first "LPW1" in the buffer, or `avail` when there is none. */
static size_t find_magic(const uint8_t *buf, size_t avail)
{
  size_t i;

  if (avail < 4u) {
    return avail;
  }
  for (i = 0; i + 4u <= avail; i++) {
    if (memcmp(buf + i, lp_magic, 4) == 0) {
      return i;
    }
  }
  return avail;
}

/* Drop the bytes the parser has given away, so the buffer holds only what is
 * still to be read.  The offset follows: it is the place of buf[0] in the
 * stream. */
static void stream_compact(lp_stream_t *stream)
{
  size_t rest;

  if (stream->pos == 0u) {
    return;
  }
  rest = stream->len - stream->pos;
  if (rest > 0u) {
    memmove(stream->buf, stream->buf + stream->pos, rest);
  }
  stream->offset += (uint64_t)stream->pos;
  stream->len = rest;
  stream->pos = 0;
}

static void stream_process(lp_stream_t *stream)
{
  for (;;) {
    size_t avail = stream->len - stream->pos;
    size_t magic_at;
    size_t frame_len;
    uint32_t length;
    uint8_t type;
    const uint8_t *body;

    if (avail < LP_HEADER_SIZE) {
      break; /* the header has not arrived yet */
    }

    magic_at = find_magic(stream->buf + stream->pos, avail);
    if (magic_at == avail) {
      /* no magic in the rest: the last three bytes are kept, since a magic
         may begin in them, and nothing is reported */
      size_t keep = avail > 3u ? 3u : avail;
      stream->pos += avail - keep;
      break;
    }
    if (magic_at > 0u) {
      /* the bytes before the magic are dropped and reported once */
      stream_report(stream, LP_ERR_MAGIC, stream->offset + (uint64_t)stream->pos);
      stream->pos += magic_at;
      continue;
    }

    body = stream->buf + stream->pos;
    type = body[5];
    length = get_u32(body + 8);

    if (body[4] != LP_VERSION) {
      /* the version comes before the length and the checksum */
      stream_report(stream, LP_ERR_VERSION, stream->offset + (uint64_t)stream->pos);
      frame_len = LP_FRAME_OVERHEAD + (size_t)length;
      if (length <= LP_MAX_PAYLOAD && frame_len <= avail &&
          get_u32(body + LP_HEADER_SIZE + length) == lp_crc32(body, LP_HEADER_SIZE + (size_t)length)) {
        /* the header is intact and the checksum is good, so the length can be
           trusted and the whole frame is skipped */
        stream->pos += frame_len;
      } else {
        /* the length cannot be trusted: one byte is dropped and the next
           magic is searched from there */
        stream->pos += 1u;
      }
      continue;
    }
    if (length > LP_MAX_PAYLOAD) {
      stream_report(stream, LP_ERR_OVERSIZE, stream->offset + (uint64_t)stream->pos);
      stream->pos += LP_HEADER_SIZE; /* skip the header and look for the next frame */
      continue;
    }
    frame_len = LP_FRAME_OVERHEAD + (size_t)length;
    if (frame_len > stream->cap) {
      /* the frame will never fit in the buffer: report it and resynchronise */
      stream_report(stream, LP_ERR_BUFFER, (stream->offset + stream->pos));
      stream->pos += LP_HEADER_SIZE;
      continue;
    }
    if (frame_len > avail) {
      break; /* the frame is not complete yet: wait for more bytes */
    }

    if (get_u32(body + LP_HEADER_SIZE + length) != lp_crc32(body, LP_HEADER_SIZE + (size_t)length)) {
      stream_report(stream, LP_ERR_CRC, stream->offset + (uint64_t)stream->pos);
      stream->pos += 1u; /* skip one byte and look for the next magic */
      continue;
    }
    if (!lp_type_is_known(type)) {
      stream_report(stream, LP_ERR_TYPE, (stream->offset + stream->pos));
      stream->pos += frame_len;
      continue;
    }
    if (!lp_type_allowed(type, stream->dir)) {
      stream_report(stream, LP_ERR_DIRECTION, (stream->offset + stream->pos));
      stream->pos += frame_len;
      continue;
    }

    {
      lp_frame_t frame;
      frame.type = type;
      frame.flags = get_u16(body + 6);
      frame.length = length;
      frame.payload = (length > 0u) ? body + LP_HEADER_SIZE : NULL;
      if (stream->on_frame != NULL) {
        stream->on_frame(stream->user, &frame, stream->offset + (uint64_t)stream->pos);
      }
    }
    stream->pos += frame_len;
  }
}

lp_status_t lp_stream_feed(lp_stream_t *stream, const uint8_t *data, size_t len, size_t *consumed)
{
  size_t taken;

  /* A caller that cannot learn how many bytes were taken cannot feed the
     rest of them, so a feed without a place for the count is refused and
     nothing is fed (docs/DECISIONS.md, D4, rule 1). */
  if (consumed == NULL) {
    return LP_ERR_RANGE;
  }
  *consumed = 0;
  if (stream == NULL || stream->buf == NULL) {
    return LP_ERR_RANGE;
  }
  if (data == NULL && len > 0u) {
    return LP_ERR_RANGE;
  }

  /* give the room back that the frames already read have taken */
  stream_compact(stream);

  /* take as many bytes as fit; the rest stays with the caller */
  taken = len;
  if (taken > stream->cap - stream->len) {
    taken = stream->cap - stream->len;
  }
  if (taken > 0u) {
    memcpy(stream->buf + stream->len, data, taken);
    stream->len += taken;
  }

  stream_process(stream);

  /* the frames that were read leave room for the next feed */
  stream_compact(stream);

  *consumed = taken;
  return LP_OK;
}
