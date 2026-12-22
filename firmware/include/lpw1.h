/* SPDX-License-Identifier: GPL-3.0-or-later
 *
 * LPW-1, the librejet wire protocol, in C11.
 *
 * This is the printer side of protocol/lpw1.py, the reference codec the host
 * software and the golden vectors in protocol/golden/ are written against.
 * Every byte layout below comes from that module; the two must not drift
 * apart.  Where this header is stricter than the reference (unknown frame
 * types and frames in the wrong direction are refused) the difference is
 * marked, because the firmware wants it that way.
 *
 * The library never allocates: every buffer belongs to the caller and every
 * decoded payload points into the buffer it was handed.
 */
#ifndef LPW1_H
#define LPW1_H

#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

/* ---- framing ------------------------------------------------------------- */

#define LP_VERSION        1u
#define LP_HEADER_SIZE    12u  /* magic, version, type, flags, length */
#define LP_CRC_SIZE       4u
#define LP_FRAME_OVERHEAD (LP_HEADER_SIZE + LP_CRC_SIZE)
#define LP_MAX_PAYLOAD    (1u << 24) /* a larger payload is refused */

/* ---- frame types --------------------------------------------------------- */

typedef enum {
  LP_T_HELLO     = 0x01,
  LP_T_PAGE      = 0x02,
  LP_T_SWATH     = 0x04,
  LP_T_JOB_START = 0x06,
  LP_T_JOB_END   = 0x08,
  LP_T_COMMIT    = 0x0A,
  LP_T_CANCEL    = 0x0C,
  LP_T_STATE     = 0x10,
  LP_T_PROGRESS  = 0x12,
  LP_T_ERROR     = 0x14,
  LP_T_DATA_ACK  = 0x16,
  LP_T_DEBUG     = 0x18
} lp_type_t;

/* ---- error codes --------------------------------------------------------- */

/* The code the printer reports in an ERROR frame.  The payload itself is
 * lp_error_t, below. */
typedef enum {
  LP_E_CRC         = 1,
  LP_E_PROTOCOL    = 2,
  LP_E_BUSY        = 3,
  LP_E_NO_MEDIA    = 4,
  LP_E_JAM         = 5,
  LP_E_COVER_OPEN  = 6,
  LP_E_UNSUPPORTED = 7,
  LP_E_OVERFLOW    = 8,
  LP_E_TRANSPORT   = 9,
  LP_E_SENSOR      = 10,
  LP_E_HEAD        = 11,
  LP_E_MOTOR       = 12,
  LP_E_TEMP        = 13,
  LP_E_HW          = 14,
  LP_E_MEMORY      = 15,
  LP_E_FUSER       = 16,
  LP_E_IO          = 17
} lp_error_code_t;

/* ---- printer states ------------------------------------------------------ */

/* The state the printer reports in a STATE frame.  The payload itself is
 * lp_state_t, below. */
typedef enum {
  LP_S_IDLE     = 0,
  LP_S_PRINTING = 1,
  LP_S_OFFLINE  = 2,
  LP_S_ERROR    = 3
} lp_printer_state_t;

/* ---- page and swath constants -------------------------------------------- */

#define LP_PLANE_SET_K    0u
#define LP_PLANE_SET_CMYK 1u
#define LP_SIDE_FRONT     0u
#define LP_SIDE_BACK      1u
#define LP_BITS_PER_PIXEL 1u

/* Payload sizes of the fixed layouts. */
#define LP_PAGE_PAYLOAD_SIZE     20u
#define LP_SWATH_HEADER_SIZE     20u
#define LP_JOB_PAYLOAD_SIZE      4u
#define LP_STATE_PAYLOAD_SIZE    20u
#define LP_PROGRESS_PAYLOAD_SIZE 20u
#define LP_ERROR_HEADER_SIZE     8u
#define LP_DEBUG_HEADER_SIZE     1u
#define LP_HELLO_HEADER_SIZE     4u

/* ---- results ------------------------------------------------------------- */

typedef enum {
  LP_OK             = 0,
  LP_ERR_TRUNCATED  = -1, /* the buffer holds only part of a frame */
  LP_ERR_MAGIC      = -2, /* the frame does not start with "LPW1" */
  LP_ERR_VERSION    = -3, /* the frame announces another protocol version */
  LP_ERR_CRC        = -4, /* the checksum does not match the frame */
  LP_ERR_OVERSIZE   = -5, /* the payload is larger than LP_MAX_PAYLOAD */
  LP_ERR_TYPE       = -6, /* the frame type is not one of the known ones */
  LP_ERR_DIRECTION  = -7, /* the frame does not travel in this direction */
  LP_ERR_PAYLOAD    = -8, /* the payload does not match the layout of its type */
  LP_ERR_BUFFER     = -9, /* the caller's buffer is too small */
  LP_ERR_RANGE      = -10 /* an argument is out of range */
} lp_status_t;

/* Which way a frame travels.  LP_DIR_ANY accepts both directions. */
typedef enum {
  LP_DIR_ANY              = 0,
  LP_DIR_HOST_TO_PRINTER  = 1,
  LP_DIR_PRINTER_TO_HOST  = 2
} lp_direction_t;

/* ---- header and frame ---------------------------------------------------- */

typedef struct {
  uint8_t  magic[4];
  uint8_t  version;
  uint8_t  type;
  uint16_t flags;
  uint32_t length; /* payload length */
} lp_header_t;

typedef struct {
  uint8_t        type;
  uint16_t       flags;
  uint32_t       length;    /* payload length */
  const uint8_t *payload;   /* points into the caller's buffer */
} lp_frame_t;

/* ---- payloads ------------------------------------------------------------ */

typedef struct {
  uint32_t job_id;
  uint32_t page_no;
  uint8_t  side;
  uint8_t  tray;
  uint8_t  plane_set;
  uint8_t  reserved;
  uint16_t width_px;
  uint16_t height_px;
  uint16_t plane_count;
  uint16_t reserved2;
} lp_page_t;

typedef struct {
  uint32_t       job_id;
  uint32_t       page_no;
  uint32_t       row;
  uint16_t       rows;
  uint16_t       width_px;
  uint16_t       plane_count;
  uint16_t       row_bytes;
  const uint8_t *data;   /* the raster, rows * plane_count * row_bytes bytes */
  uint32_t       data_len;
} lp_swath_t;

typedef struct {
  uint32_t job_id;
} lp_job_t;

typedef struct {
  uint8_t  state;
  uint8_t  tray;
  uint8_t  media;
  uint8_t  duplex;
  uint8_t  media_present;
  uint8_t  cover_open;
  uint8_t  committed;
  uint8_t  reserved;
  uint32_t job_id;
  uint32_t pages_completed;
  uint32_t error_code;
} lp_state_t;

typedef struct {
  uint32_t job_id;
  uint32_t page_no;
  uint32_t side;
  uint32_t rows_done;
  uint32_t rows_total;
} lp_progress_t;

typedef struct {
  uint32_t       job_id;
  uint16_t       code;        /* an lp_error_t */
  const uint8_t *message;     /* UTF-8 */
  uint32_t       message_len;
} lp_error_t;

typedef struct {
  uint8_t       channel;
  const uint8_t *text;        /* UTF-8 */
  uint32_t       text_len;
} lp_debug_t;

typedef struct {
  const uint8_t *json;        /* the capabilities document, UTF-8 */
  uint32_t       json_len;
} lp_hello_t;

/* A numeric field of a decoded payload, named as in protocol/lpw1.py. */
typedef struct {
  const char *name;
  uint64_t    value;
} lp_field_t;

/* ---- helpers ------------------------------------------------------------- */

/* CRC-32 as zlib computes it: the same function the reference codec uses. */
uint32_t lp_crc32(const uint8_t *data, size_t len);

/* "HELLO", "PAGE", ... or NULL for an unknown type. */
const char *lp_type_name(uint8_t type);
/* "CRC", "JAM", ... or NULL for an unknown code. */
const char *lp_error_name(uint16_t code);
/* A short name of a status, for logs. */
const char *lp_status_name(lp_status_t status);
/* The LPW-1 error code a status corresponds to. */
uint16_t lp_status_error_code(lp_status_t status);

/* Is the type one of the ones the protocol defines? */
int lp_type_is_known(uint8_t type);
/* May a frame of this type travel in this direction? */
int lp_type_allowed(uint8_t type, lp_direction_t dir);

/* Bytes one row of one plane occupies.  The count is made in 64 bits, so a
 * width that does not fit in a row does not wrap. */
uint32_t lp_row_bytes(uint32_t width_px);
/* Bytes the raster of a swath occupies: rows, planes and row bytes, made in
 * 64 bits. */
uint64_t lp_swath_data_bytes(uint32_t rows, uint32_t plane_count, uint32_t width_px);

/* Pack 0/1 values MSB first (bit 7 of byte 0 is pixel 0); padding bits are 0.
 * The input `bits` holds `count` bytes and the output `out` holds
 * (count + 7) / 8 of them. */
lp_status_t lp_pack_row(const uint8_t *bits, size_t count, uint8_t *out, size_t cap, size_t *out_len);
/* Unpack `count` bits the same way.  The input `data` holds (count + 7) / 8
 * bytes and the output `bits` holds `count` of them. */
lp_status_t lp_unpack_row(const uint8_t *data, size_t count, uint8_t *bits, size_t cap);

/* ---- frames -------------------------------------------------------------- */

/* Write the 12 header bytes of a frame. */
lp_status_t lp_header_encode(uint8_t type, uint16_t flags, uint32_t length, uint8_t out[LP_HEADER_SIZE]);
/* Read the 12 header bytes of a frame; no magic, version or size check. */
lp_status_t lp_header_decode(const uint8_t *buf, size_t len, lp_header_t *out);

/* Write a whole frame, header, payload and checksum. */
lp_status_t lp_frame_encode(uint8_t type, uint16_t flags,
                             const uint8_t *payload, uint32_t payload_len,
                             uint8_t *out, size_t cap, size_t *out_len);

/* Read one frame from the front of `buf`.
 *
 * On LP_OK the frame is in `out` and `*consumed` holds its length; the
 * payload points into `buf`.  LP_ERR_TRUNCATED means the buffer holds only
 * part of a frame: wait for more bytes and try again.
 *
 * Unlike the reference decoder, which hands out any type it sees, this one
 * refuses a type it does not know (LP_ERR_TYPE) and a frame that travels in
 * the wrong direction (LP_ERR_DIRECTION).  LP_DIR_ANY lifts the direction
 * check only.
 */
lp_status_t lp_frame_decode(const uint8_t *buf, size_t len, lp_direction_t dir,
                             lp_frame_t *out, size_t *consumed);

/* ---- payload codecs ------------------------------------------------------ */

lp_status_t lp_page_encode(const lp_page_t *page, uint8_t out[LP_PAGE_PAYLOAD_SIZE]);
lp_status_t lp_page_decode(const uint8_t *payload, size_t len, lp_page_t *out);

lp_status_t lp_swath_encode(const lp_swath_t *swath, uint8_t *out, size_t cap, size_t *out_len);
lp_status_t lp_swath_decode(const uint8_t *payload, size_t len, lp_swath_t *out);

lp_status_t lp_job_encode(const lp_job_t *job, uint8_t out[LP_JOB_PAYLOAD_SIZE]);
lp_status_t lp_job_decode(const uint8_t *payload, size_t len, lp_job_t *out);

lp_status_t lp_state_encode(const lp_state_t *state, uint8_t out[LP_STATE_PAYLOAD_SIZE]);
lp_status_t lp_state_decode(const uint8_t *payload, size_t len, lp_state_t *out);

lp_status_t lp_progress_encode(const lp_progress_t *progress, uint8_t out[LP_PROGRESS_PAYLOAD_SIZE]);
lp_status_t lp_progress_decode(const uint8_t *payload, size_t len, lp_progress_t *out);

lp_status_t lp_error_encode(const lp_error_t *error, uint8_t *out, size_t cap, size_t *out_len);
lp_status_t lp_error_decode(const uint8_t *payload, size_t len, lp_error_t *out);

lp_status_t lp_debug_encode(const lp_debug_t *debug, uint8_t *out, size_t cap, size_t *out_len);
lp_status_t lp_debug_decode(const uint8_t *payload, size_t len, lp_debug_t *out);

lp_status_t lp_hello_encode(const lp_hello_t *hello, uint8_t *out, size_t cap, size_t *out_len);
lp_status_t lp_hello_decode(const uint8_t *payload, size_t len, lp_hello_t *out);

/* The numeric fields of a payload, in the order protocol/lpw1.py lists them.
 *
 * Returns the number of fields written, or a negative lp_status_t.  Strings
 * (the error message, the debug text, the capabilities document) are not
 * numeric fields and are not listed.
 */
int lp_body_fields(uint8_t type, const uint8_t *payload, size_t payload_len,
                   lp_field_t *out, size_t max);

/* ---- streaming parser ---------------------------------------------------- */

/* Called for every complete frame.  The frame points into the parser's
 * buffer and is valid until the next lp_stream_feed().  The offset is the
 * place of the frame in the stream, counted from the first byte the parser
 * was fed. */
typedef void (*lp_frame_cb)(void *user, const lp_frame_t *frame, uint64_t offset);
/* Called for every damaged byte sequence the parser skips.  The offset is the
 * place of the damage in the stream, counted from the first byte, whatever
 * the sizes of the feeds. */
typedef void (*lp_error_cb)(void *user, lp_status_t status, uint64_t offset);

typedef struct {
  uint8_t       *buf;      /* the caller's buffer */
  size_t         cap;      /* its size */
  size_t         len;      /* bytes held in it */
  size_t         pos;      /* bytes already given away */
  uint64_t       offset;   /* the place of buf[0] in the stream */
  lp_direction_t dir;
  lp_frame_cb    on_frame;
  lp_error_cb    on_error;
  void          *user;
} lp_stream_t;

/* Prepare a parser over a buffer of `cap` bytes.  The buffer must be able to
 * hold the largest frame the peer may send, header and checksum included;
 * a frame that will never fit is refused (see below). */
void lp_stream_init(lp_stream_t *stream, uint8_t *buf, size_t cap, lp_direction_t dir);

/* Take more bytes from the stream.
 *
 * The parser copies as many of the bytes as fit in its buffer, tells the
 * caller how many it took through `consumed` and reads what it holds: every
 * frame that is complete now is handed to the frame callback, a frame that
 * is still incomplete waits for the next call, and damaged input is reported
 * and skipped, so a transport glitch never wedges the reader.
 *
 * A feed is never refused and never loses bytes: what does not fit stays
 * with the caller, who feeds it again later.  The bytes of the stream are
 * counted from the first one, whatever the sizes of the feeds, so the offset
 * of a frame or of a piece of damage is a place in the stream.
 *
 * `consumed` is never NULL: a caller that cannot learn how many bytes were
 * taken cannot feed the rest of them.  A feed without a place for the count
 * is refused with LP_ERR_RANGE and feeds nothing (docs/DECISIONS.md, D4,
 * rule 1).
 *
 * The return value is LP_OK, or LP_ERR_RANGE when the arguments are wrong.
 * LP_ERR_BUFFER is not returned here: it is the status of the report the
 * parser makes for a frame that can never fit in its buffer.
 */
lp_status_t lp_stream_feed(lp_stream_t *stream, const uint8_t *data, size_t len, size_t *consumed);

/* Bytes still held, waiting for the rest of a frame. */
size_t lp_stream_buffered(const lp_stream_t *stream);

#ifdef __cplusplus
}
#endif

#endif /* LPW1_H */
