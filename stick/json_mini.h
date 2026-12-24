// json_mini.h: a very small JSON reader and the escaping needed to write it. Plain C++ (tested on
// service). Only what the stick needs: objects, arrays, strings, numbers, true/false/null.
// Used for the stored remotes and the remotes backup the page sends back.
#pragma once
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string>
#include <vector>
#include <utility>

namespace js {

struct Value {
  enum Type : uint8_t { NUL, BOOL, NUM, STR, ARR, OBJ } type = NUL;
  bool b = false;
  double num = 0;
  std::string str;
  std::vector<Value> arr;
  std::vector<std::pair<std::string, Value>> obj;

  const Value *get(const char *key) const {
    if (type != OBJ) return nullptr;
    for (auto &kv : obj) if (kv.first == key) return &kv.second;
    return nullptr;
  }
  std::string getStr(const char *key, const char *dflt = "") const {
    const Value *v = get(key);
    return v && v->type == STR ? v->str : std::string(dflt);
  }
  double getNum(const char *key, double dflt = 0) const {
    const Value *v = get(key);
    return v && v->type == NUM ? v->num : dflt;
  }
};

struct Parser {
  const char *p, *end;
  int depth = 0;
  void ws() { while (p < end && (*p == ' ' || *p == '\n' || *p == '\r' || *p == '\t')) p++; }
  bool lit(const char *s) {
    const char *q = p;
    while (*s) { if (q >= end || *q != *s) return false; q++; s++; }
    p = q;
    return true;
  }
  bool str(std::string &out) {
    if (p >= end || *p != '"') return false;
    p++;
    while (p < end && *p != '"') {
      char c = *p++;
      if (c == '\\') {
        if (p >= end) return false;
        char e = *p++;
        switch (e) {
          case 'n': out += '\n'; break;
          case 't': out += '\t'; break;
          case 'r': out += '\r'; break;
          case 'b': out += '\b'; break;
          case 'f': out += '\f'; break;
          case 'u': {
            if (end - p < 4) return false;
            unsigned cp = (unsigned)strtoul(std::string(p, 4).c_str(), nullptr, 16);
            p += 4;
            if (cp < 0x80) out += (char)cp;
            else if (cp < 0x800) { out += (char)(0xC0 | (cp >> 6)); out += (char)(0x80 | (cp & 0x3F)); }
            else { out += (char)(0xE0 | (cp >> 12)); out += (char)(0x80 | ((cp >> 6) & 0x3F)); out += (char)(0x80 | (cp & 0x3F)); }
            break;
          }
          default: out += e;
        }
      } else out += c;
    }
    if (p >= end) return false;
    p++;
    return true;
  }
  bool value(Value &v) {
    if (++depth > 20) return false;
    ws();
    if (p >= end) return false;
    bool ok = true;
    if (*p == '{') {
      v.type = Value::OBJ; p++; ws();
      if (p < end && *p == '}') p++;
      else for (;;) {
        ws();
        std::string k;
        if (!str(k)) { ok = false; break; }
        ws();
        if (p >= end || *p != ':') { ok = false; break; }
        p++;
        v.obj.push_back(std::make_pair(k, Value()));
        if (!value(v.obj.back().second)) { ok = false; break; }
        ws();
        if (p < end && *p == ',') { p++; continue; }
        if (p < end && *p == '}') { p++; break; }
        ok = false; break;
      }
    } else if (*p == '[') {
      v.type = Value::ARR; p++; ws();
      if (p < end && *p == ']') p++;
      else for (;;) {
        v.arr.push_back(Value());
        if (!value(v.arr.back())) { ok = false; break; }
        ws();
        if (p < end && *p == ',') { p++; continue; }
        if (p < end && *p == ']') { p++; break; }
        ok = false; break;
      }
    } else if (*p == '"') {
      v.type = Value::STR;
      ok = str(v.str);
    } else if (lit("true")) { v.type = Value::BOOL; v.b = true; }
    else if (lit("false")) { v.type = Value::BOOL; v.b = false; }
    else if (lit("null")) { v.type = Value::NUL; }
    else {
      char *q;
      std::string tmp(p, (size_t)(end - p) < 40 ? (size_t)(end - p) : 40);
      v.num = strtod(tmp.c_str(), &q);
      if (q == tmp.c_str()) ok = false;
      else { v.type = Value::NUM; p += q - tmp.c_str(); }
    }
    depth--;
    return ok;
  }
};

inline bool parse(const char *text, size_t len, Value &out) {
  Parser ps{text, text + len};
  out = Value();
  if (!ps.value(out)) return false;
  ps.ws();
  return ps.p == ps.end;
}
inline bool parse(const std::string &s, Value &out) { return parse(s.data(), s.size(), out); }

// A string written as JSON, quotes included.
inline std::string quote(const std::string &s) {
  std::string o = "\"";
  for (unsigned char c : s) {
    if (c == '"') o += "\\\"";
    else if (c == '\\') o += "\\\\";
    else if (c == '\n') o += "\\n";
    else if (c == '\r') o += "\\r";
    else if (c == '\t') o += "\\t";
    else if (c < 0x20) { char b[8]; snprintf(b, sizeof b, "\\u%04x", c); o += b; }
    else o += (char)c;
  }
  return o + "\"";
}

}  // namespace js
