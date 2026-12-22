/* SPDX-License-Identifier: GPL-3.0-or-later
 *
 * A small JSON reader, for the firmware simulator.
 *
 * The capabilities document of a printer is JSON (docs/PROTOCOL.md, HELLO).
 * The protocol library does not read it: it checks the length of the document
 * and hands the bytes over (firmware/README.md, "Known limits").  The
 * simulator is the printer, so it needs a reader of its own to answer a PAGE
 * header it can print.
 *
 * The reader reads the whole document into a tree of values.  It is not a
 * general purpose library: it reads what RFC 8259 says a JSON document is
 * and refuses the rest.
 */
#ifndef SIM_JSON_H
#define SIM_JSON_H

#include <stddef.h>

typedef enum {
  JSON_NULL = 0,
  JSON_BOOL,
  JSON_NUMBER,
  JSON_STRING,
  JSON_ARRAY,
  JSON_OBJECT
} json_type_t;

typedef struct json_value json_value_t;

typedef struct {
  char        *key;
  json_value_t *value;
} json_member_t;

struct json_value {
  json_type_t    type;
  int            boolean;    /* JSON_BOOL */
  double         number;     /* JSON_NUMBER */
  char          *string;     /* JSON_STRING: the text, NUL ended */
  json_member_t *members;    /* JSON_OBJECT */
  size_t         member_count;
  json_value_t **items;      /* JSON_ARRAY */
  size_t         item_count;
};

/* Read one document.  Returns NULL when the text is not a JSON document; the
 * reason is then in `error`, which the caller must have emptied first. */
json_value_t *json_parse(const char *text, size_t len, char *error, size_t error_len);

/* Give back a tree and everything in it. */
void json_free(json_value_t *value);

/* The member of an object, or NULL. */
const json_value_t *json_member(const json_value_t *object, const char *key);

/* What a value is, and what it holds.  The accessors answer 0 or NULL for a
 * value of another kind, so a caller never has to look at the type itself. */
int         json_is_number(const json_value_t *value);
int         json_is_string(const json_value_t *value);
int         json_is_bool(const json_value_t *value);
int         json_is_array(const json_value_t *value);
int         json_is_object(const json_value_t *value);
double      json_number(const json_value_t *value);
int         json_bool(const json_value_t *value);
const char *json_string(const json_value_t *value);

#endif /* SIM_JSON_H */
