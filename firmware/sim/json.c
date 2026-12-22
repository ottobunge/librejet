/* SPDX-License-Identifier: GPL-3.0-or-later
 *
 * A small JSON reader, for the firmware simulator.  See json.h.
 */
#include "json.h"

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

typedef struct {
  const char *text;
  size_t      len;
  size_t      pos;
  char       *error;
  size_t      error_len;
} json_parser_t;

/* ---- the reader ------------------------------------------------------------ */

static void json_fail(json_parser_t *parser, const char *message)
{
  if (parser->error != NULL && parser->error_len > 0u && parser->error[0] == '\0') {
    snprintf(parser->error, parser->error_len, "%s at byte %lu", message,
             (unsigned long)parser->pos);
  }
}

static void json_skip_space(json_parser_t *parser)
{
  while (parser->pos < parser->len) {
    char c = parser->text[parser->pos];

    if (c == ' ' || c == '\t' || c == '\n' || c == '\r') {
      parser->pos++;
    } else {
      break;
    }
  }
}

static json_value_t *json_new(json_type_t type)
{
  json_value_t *value = calloc(1, sizeof *value);

  if (value != NULL) {
    value->type = type;
  }
  return value;
}

void json_free(json_value_t *value)
{
  size_t i;

  if (value == NULL) {
    return;
  }
  switch (value->type) {
    case JSON_STRING:
      free(value->string);
      break;
    case JSON_ARRAY:
      for (i = 0; i < value->item_count; i++) {
        json_free(value->items[i]);
      }
      free(value->items);
      break;
    case JSON_OBJECT:
      for (i = 0; i < value->member_count; i++) {
        free(value->members[i].key);
        json_free(value->members[i].value);
      }
      free(value->members);
      break;
    default:
      break;
  }
  free(value);
}

/* ---- strings --------------------------------------------------------------- */

static int json_hex4(const char *text, unsigned *out)
{
  unsigned value = 0;
  int i;

  for (i = 0; i < 4; i++) {
    char c = text[i];

    value <<= 4;
    if (c >= '0' && c <= '9') {
      value |= (unsigned)(c - '0');
    } else if (c >= 'a' && c <= 'f') {
      value |= (unsigned)(c - 'a' + 10);
    } else if (c >= 'A' && c <= 'F') {
      value |= (unsigned)(c - 'A' + 10);
    } else {
      return 0;
    }
  }
  *out = value;
  return 1;
}

/* Write one code point as UTF-8. */
static void json_utf8(unsigned code, char *out, size_t *len)
{
  if (code < 0x80u) {
    out[(*len)++] = (char)code;
  } else if (code < 0x800u) {
    out[(*len)++] = (char)(0xC0u | (code >> 6));
    out[(*len)++] = (char)(0x80u | (code & 0x3Fu));
  } else if (code < 0x10000u) {
    out[(*len)++] = (char)(0xE0u | (code >> 12));
    out[(*len)++] = (char)(0x80u | ((code >> 6) & 0x3Fu));
    out[(*len)++] = (char)(0x80u | (code & 0x3Fu));
  } else {
    out[(*len)++] = (char)(0xF0u | (code >> 18));
    out[(*len)++] = (char)(0x80u | ((code >> 12) & 0x3Fu));
    out[(*len)++] = (char)(0x80u | ((code >> 6) & 0x3Fu));
    out[(*len)++] = (char)(0x80u | (code & 0x3Fu));
  }
}

/* Read the string the parser is on.  The parser is on the opening quote.
 * Returns the text, NUL ended, or NULL when the string is not closed. */
static char *json_parse_string(json_parser_t *parser)
{
  size_t start;
  size_t out_len = 0;
  char *out;

  parser->pos++; /* the opening quote */
  start = parser->pos;
  /* the text of a string is never longer than the document */
  out = malloc(parser->len - start + 1u);
  if (out == NULL) {
    json_fail(parser, "out of memory");
    return NULL;
  }

  while (parser->pos < parser->len) {
    unsigned char c = (unsigned char)parser->text[parser->pos];

    if (c == '"') {
      parser->pos++;
      out[out_len] = '\0';
      return out;
    }
    if (c < 0x20u) {
      json_fail(parser, "a control character in a string");
      free(out);
      return NULL;
    }
    if (c != '\\') {
      out[out_len++] = (char)c;
      parser->pos++;
      continue;
    }

    parser->pos++;
    if (parser->pos >= parser->len) {
      json_fail(parser, "a string that ends in a backslash");
      free(out);
      return NULL;
    }
    c = (unsigned char)parser->text[parser->pos++];
    switch (c) {
      case '"':  out[out_len++] = '"';  break;
      case '\\': out[out_len++] = '\\'; break;
      case '/':  out[out_len++] = '/';  break;
      case 'b':  out[out_len++] = '\b'; break;
      case 'f':  out[out_len++] = '\f'; break;
      case 'n':  out[out_len++] = '\n'; break;
      case 'r':  out[out_len++] = '\r'; break;
      case 't':  out[out_len++] = '\t'; break;
      case 'u': {
        unsigned code = 0;

        if (parser->pos + 4u > parser->len || !json_hex4(parser->text + parser->pos, &code)) {
          json_fail(parser, "a bad escape in a string");
          free(out);
          return NULL;
        }
        parser->pos += 4u;
        if (code >= 0xD800u && code <= 0xDBFFu && parser->pos + 6u <= parser->len &&
            parser->text[parser->pos] == '\\' && parser->text[parser->pos + 1u] == 'u') {
          unsigned low = 0;

          if (json_hex4(parser->text + parser->pos + 2u, &low) && low >= 0xDC00u && low <= 0xDFFFu) {
            code = 0x10000u + ((code - 0xD800u) << 10) + (low - 0xDC00u);
            parser->pos += 6u;
          }
        }
        json_utf8(code, out, &out_len);
        break;
      }
      default:
        json_fail(parser, "an unknown escape in a string");
        free(out);
        return NULL;
    }
  }

  json_fail(parser, "a string that is not closed");
  free(out);
  return NULL;
}

/* ---- numbers --------------------------------------------------------------- */

/* Read a number.  The grammar is the one of RFC 8259. */
static int json_parse_number(json_parser_t *parser, double *out)
{
  size_t start = parser->pos;
  size_t end;
  char *text;
  double value;

  if (parser->pos < parser->len && parser->text[parser->pos] == '-') {
    parser->pos++;
  }
  if (parser->pos >= parser->len) {
    json_fail(parser, "a number that ends");
    return 0;
  }
  if (parser->text[parser->pos] == '0') {
    parser->pos++;
  } else if (parser->text[parser->pos] >= '1' && parser->text[parser->pos] <= '9') {
    while (parser->pos < parser->len && parser->text[parser->pos] >= '0' &&
           parser->text[parser->pos] <= '9') {
      parser->pos++;
    }
  } else {
    json_fail(parser, "a number that does not start with a digit");
    return 0;
  }
  if (parser->pos < parser->len && parser->text[parser->pos] == '.') {
    parser->pos++;
    if (parser->pos >= parser->len || parser->text[parser->pos] < '0' ||
        parser->text[parser->pos] > '9') {
      json_fail(parser, "a fraction without a digit");
      return 0;
    }
    while (parser->pos < parser->len && parser->text[parser->pos] >= '0' &&
           parser->text[parser->pos] <= '9') {
      parser->pos++;
    }
  }
  if (parser->pos < parser->len && (parser->text[parser->pos] == 'e' ||
                                    parser->text[parser->pos] == 'E')) {
    parser->pos++;
    if (parser->pos < parser->len && (parser->text[parser->pos] == '+' ||
                                      parser->text[parser->pos] == '-')) {
      parser->pos++;
    }
    if (parser->pos >= parser->len || parser->text[parser->pos] < '0' ||
        parser->text[parser->pos] > '9') {
      json_fail(parser, "an exponent without a digit");
      return 0;
    }
    while (parser->pos < parser->len && parser->text[parser->pos] >= '0' &&
           parser->text[parser->pos] <= '9') {
      parser->pos++;
    }
  }

  end = parser->pos;
  text = malloc(end - start + 1u);
  if (text == NULL) {
    json_fail(parser, "out of memory");
    return 0;
  }
  memcpy(text, parser->text + start, end - start);
  text[end - start] = '\0';
  value = strtod(text, NULL);
  free(text);
  *out = value;
  return 1;
}

/* ---- the values ------------------------------------------------------------ */

static json_value_t *json_parse_value(json_parser_t *parser);

static json_value_t *json_parse_array(json_parser_t *parser)
{
  json_value_t *array = json_new(JSON_ARRAY);
  size_t cap = 0;

  if (array == NULL) {
    json_fail(parser, "out of memory");
    return NULL;
  }
  parser->pos++; /* '[' */
  json_skip_space(parser);
  if (parser->pos < parser->len && parser->text[parser->pos] == ']') {
    parser->pos++;
    return array;
  }

  for (;;) {
    json_value_t *item = json_parse_value(parser);
    json_value_t **grown;

    if (item == NULL) {
      json_free(array);
      return NULL;
    }
    if (array->item_count == cap) {
      size_t next = (cap == 0u) ? 8u : cap * 2u;

      grown = realloc(array->items, next * sizeof *grown);
      if (grown == NULL) {
        json_free(item);
        json_free(array);
        json_fail(parser, "out of memory");
        return NULL;
      }
      array->items = grown;
      cap = next;
    }
    array->items[array->item_count++] = item;

    json_skip_space(parser);
    if (parser->pos < parser->len && parser->text[parser->pos] == ',') {
      parser->pos++;
      json_skip_space(parser);
      continue;
    }
    if (parser->pos < parser->len && parser->text[parser->pos] == ']') {
      parser->pos++;
      return array;
    }
    json_fail(parser, "a value must be followed by a comma or a bracket");
    json_free(array);
    return NULL;
  }
}

static json_value_t *json_parse_object(json_parser_t *parser)
{
  json_value_t *object = json_new(JSON_OBJECT);
  size_t cap = 0;

  if (object == NULL) {
    json_fail(parser, "out of memory");
    return NULL;
  }
  parser->pos++; /* '{' */
  json_skip_space(parser);
  if (parser->pos < parser->len && parser->text[parser->pos] == '}') {
    parser->pos++;
    return object;
  }

  for (;;) {
    char *key;
    json_value_t *value;
    json_member_t *grown;

    json_skip_space(parser);
    if (parser->pos >= parser->len || parser->text[parser->pos] != '"') {
      json_fail(parser, "a key must be a string");
      json_free(object);
      return NULL;
    }
    key = json_parse_string(parser);
    if (key == NULL) {
      json_free(object);
      return NULL;
    }
    json_skip_space(parser);
    if (parser->pos >= parser->len || parser->text[parser->pos] != ':') {
      json_fail(parser, "a key must be followed by a colon");
      free(key);
      json_free(object);
      return NULL;
    }
    parser->pos++;
    value = json_parse_value(parser);
    if (value == NULL) {
      free(key);
      json_free(object);
      return NULL;
    }
    if (object->member_count == cap) {
      size_t next = (cap == 0u) ? 8u : cap * 2u;

      grown = realloc(object->members, next * sizeof *grown);
      if (grown == NULL) {
        free(key);
        json_free(value);
        json_free(object);
        json_fail(parser, "out of memory");
        return NULL;
      }
      object->members = grown;
      cap = next;
    }
    object->members[object->member_count].key = key;
    object->members[object->member_count].value = value;
    object->member_count++;

    json_skip_space(parser);
    if (parser->pos < parser->len && parser->text[parser->pos] == ',') {
      parser->pos++;
      continue;
    }
    if (parser->pos < parser->len && parser->text[parser->pos] == '}') {
      parser->pos++;
      return object;
    }
    json_fail(parser, "a member must be followed by a comma or a brace");
    json_free(object);
    return NULL;
  }
}

static json_value_t *json_parse_value(json_parser_t *parser)
{
  json_skip_space(parser);
  if (parser->pos >= parser->len) {
    json_fail(parser, "a document that ends");
    return NULL;
  }

  switch (parser->text[parser->pos]) {
    case '{':
      return json_parse_object(parser);
    case '[':
      return json_parse_array(parser);
    case '"': {
      json_value_t *value = json_new(JSON_STRING);
      char *text;

      if (value == NULL) {
        json_fail(parser, "out of memory");
        return NULL;
      }
      text = json_parse_string(parser);
      if (text == NULL) {
        json_free(value);
        return NULL;
      }
      value->string = text;
      return value;
    }
    case 't':
    case 'f':
    case 'n': {
      json_value_t *value;
      int boolean;

      if (parser->len - parser->pos >= 4u && memcmp(parser->text + parser->pos, "true", 4u) == 0) {
        parser->pos += 4u;
        boolean = 1;
      } else if (parser->len - parser->pos >= 5u &&
                 memcmp(parser->text + parser->pos, "false", 5u) == 0) {
        parser->pos += 5u;
        boolean = 0;
      } else if (parser->len - parser->pos >= 4u &&
                 memcmp(parser->text + parser->pos, "null", 4u) == 0) {
        parser->pos += 4u;
        boolean = 0;
        value = json_new(JSON_NULL);
        if (value == NULL) {
          json_fail(parser, "out of memory");
          return NULL;
        }
        return value;
      } else {
        json_fail(parser, "a value that is not true, false or null");
        return NULL;
      }
      value = json_new(JSON_BOOL);
      if (value == NULL) {
        json_fail(parser, "out of memory");
        return NULL;
      }
      value->boolean = boolean;
      return value;
    }
    default: {
      json_value_t *value = json_new(JSON_NUMBER);
      double number = 0.0;

      if (value == NULL) {
        json_fail(parser, "out of memory");
        return NULL;
      }
      if (!json_parse_number(parser, &number)) {
        json_free(value);
        return NULL;
      }
      value->number = number;
      return value;
    }
  }
}

json_value_t *json_parse(const char *text, size_t len, char *error, size_t error_len)
{
  json_parser_t parser;
  json_value_t *value;

  parser.text = text;
  parser.len = len;
  parser.pos = 0;
  parser.error = error;
  parser.error_len = error_len;
  if (error != NULL && error_len > 0u) {
    error[0] = '\0';
  }

  value = json_parse_value(&parser);
  if (value == NULL) {
    return NULL;
  }
  json_skip_space(&parser);
  if (parser.pos != parser.len) {
    json_fail(&parser, "text after the document");
    json_free(value);
    return NULL;
  }
  return value;
}

/* ---- what a value holds ---------------------------------------------------- */

const json_value_t *json_member(const json_value_t *object, const char *key)
{
  size_t i;

  if (object == NULL || object->type != JSON_OBJECT || key == NULL) {
    return NULL;
  }
  for (i = 0; i < object->member_count; i++) {
    if (strcmp(object->members[i].key, key) == 0) {
      return object->members[i].value;
    }
  }
  return NULL;
}

int json_is_number(const json_value_t *value)
{
  return value != NULL && value->type == JSON_NUMBER;
}

int json_is_string(const json_value_t *value)
{
  return value != NULL && value->type == JSON_STRING;
}

int json_is_bool(const json_value_t *value)
{
  return value != NULL && value->type == JSON_BOOL;
}

int json_is_array(const json_value_t *value)
{
  return value != NULL && value->type == JSON_ARRAY;
}

int json_is_object(const json_value_t *value)
{
  return value != NULL && value->type == JSON_OBJECT;
}

double json_number(const json_value_t *value)
{
  return json_is_number(value) ? value->number : 0.0;
}

int json_bool(const json_value_t *value)
{
  return (json_is_bool(value) && value->boolean) ? 1 : 0;
}

const char *json_string(const json_value_t *value)
{
  return json_is_string(value) ? value->string : NULL;
}
