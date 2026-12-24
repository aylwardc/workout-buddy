// remote_store.h: remotes and their buttons as data, and their stored form (one small JSON file per
// remote). Plain C++ (tested on service: stored -> read back gives the same timings).
//
// Stored form of a remote:
//   {"name":"TV","buttons":[{"name":"Power","kind":"NEC","addr":4,"cmd":8,"bits":32,"raw":[9000,4500,...]}]}
// "kind" is empty for a remote the stick doesn't recognise; "raw" (microseconds, on/off/on...) is always
// there and is what gets sent.
#pragma once
#include <ctype.h>
#include <stdio.h>
#include <string>
#include <vector>
#include "ir_codec.h"
#include "json_mini.h"

namespace rs {

struct Button {
  std::string name;
  ir::Proto kind = ir::UNKNOWN;
  uint32_t addr = 0, cmd = 0;
  uint8_t bits = 0;
  ir::Raw raw;
};

struct Remote {
  std::string name;
  std::vector<Button> buttons;
};

// Names compare loosely, so the page and Claude can say tv, "Samsung TV", samsung_tv or volume-up.
inline std::string squash(const std::string &s) {
  std::string o;
  for (unsigned char c : s) if (isalnum(c)) o += (char)tolower(c);
  return o;
}
inline bool sameName(const std::string &a, const std::string &b) { return squash(a) == squash(b); }

inline Button makeButton(const std::string &name, const ir::Raw &raw) {
  Button b;
  b.name = name;
  b.raw = raw;
  ir::Decoded d = ir::decode(raw);
  if (!d.repeat) { b.kind = d.proto; b.addr = d.addr; b.cmd = d.cmd; b.bits = d.bits; }
  return b;
}

inline std::string buttonJson(const Button &b) {
  std::string s = "{\"name\":" + js::quote(b.name) + ",\"kind\":" + js::quote(ir::PROTO_NAMES[b.kind]);
  char tmp[64];
  snprintf(tmp, sizeof tmp, ",\"addr\":%lu,\"cmd\":%lu,\"bits\":%u,\"raw\":[", (unsigned long)b.addr,
           (unsigned long)b.cmd, (unsigned)b.bits);
  s += tmp;
  for (size_t i = 0; i < b.raw.size(); i++) {
    snprintf(tmp, sizeof tmp, i ? ",%u" : "%u", (unsigned)b.raw[i]);
    s += tmp;
  }
  return s + "]}";
}

inline std::string toJson(const Remote &r) {
  std::string s = "{\"name\":" + js::quote(r.name) + ",\"buttons\":[";
  for (size_t i = 0; i < r.buttons.size(); i++) {
    if (i) s += ",";
    s += buttonJson(r.buttons[i]);
  }
  return s + "]}";
}

inline bool fromJson(const js::Value &v, Remote &r) {
  if (v.type != js::Value::OBJ) return false;
  r = Remote();
  r.name = v.getStr("name");
  if (r.name.empty()) return false;
  const js::Value *bs = v.get("buttons");
  if (bs && bs->type == js::Value::ARR) {
    for (const js::Value &bv : bs->arr) {
      Button b;
      b.name = bv.getStr("name");
      if (b.name.empty()) continue;
      b.kind = ir::protoFromName(bv.getStr("kind"));
      b.addr = (uint32_t)bv.getNum("addr");
      b.cmd = (uint32_t)bv.getNum("cmd");
      b.bits = (uint8_t)bv.getNum("bits");
      const js::Value *raw = bv.get("raw");
      if (raw && raw->type == js::Value::ARR)
        for (const js::Value &d : raw->arr) {
          if (d.type != js::Value::NUM) continue;
          double x = d.num;
          b.raw.push_back(x < 1 ? 1 : (x > 65535 ? 65535 : (uint16_t)x));
        }
      if (b.raw.size() % 2 == 0 && !b.raw.empty()) b.raw.pop_back();   // must end with an "on"
      if (b.raw.empty()) continue;
      r.buttons.push_back(b);
    }
  }
  return true;
}

inline bool fromJson(const std::string &text, Remote &r) {
  js::Value v;
  return js::parse(text, v) && fromJson(v, r);
}

// The ready-made Samsung TV remote: real stored buttons, made by the Samsung32 encoder.
inline Remote samsungTv() {
  Remote r;
  r.name = "Samsung TV";
  for (int i = 0; i < ir::SAMSUNG_TV_COUNT; i++)
    r.buttons.push_back(makeButton(ir::SAMSUNG_TV[i].name, ir::encodeSamsung(ir::SAMSUNG_TV_ADDR, ir::SAMSUNG_TV[i].cmd)));
  return r;
}

// The backup the page downloads (GET /ir): every remote, keyed by name, each button keyed by its name:
//   {"remotes":{"Samsung TV":{"Power":{"name":"Power","kind":"Samsung","addr":7,"cmd":2,"bits":32,"raw":[...]}}}}
inline std::string toBackup(const std::vector<Remote> &all) {
  std::string s = "{\"remotes\":{";
  for (size_t i = 0; i < all.size(); i++) {
    if (i) s += ",";
    s += js::quote(all[i].name) + ":{";
    for (size_t j = 0; j < all[i].buttons.size(); j++) {
      if (j) s += ",";
      s += js::quote(all[i].buttons[j].name) + ":" + buttonJson(all[i].buttons[j]);
    }
    s += "}";
  }
  return s + "}}";
}

// Reads a backup back: the form above, or a plain list of stored remotes ([{"name":..,"buttons":[..]}]).
inline bool fromBackup(const std::string &text, std::vector<Remote> &out, std::string &err) {
  js::Value v;
  out.clear();
  if (!js::parse(text, v)) { err = "not JSON"; return false; }
  const js::Value *rem = v.type == js::Value::OBJ ? v.get("remotes") : &v;
  if (rem && rem->type == js::Value::OBJ) {
    for (auto &kv : rem->obj) {
      if (kv.second.type != js::Value::OBJ) continue;
      js::Value one, nm, arr;
      one.type = js::Value::OBJ;
      nm.type = js::Value::STR;
      nm.str = kv.first;
      arr.type = js::Value::ARR;
      for (auto &bk : kv.second.obj) {
        js::Value b = bk.second;
        if (b.type != js::Value::OBJ) continue;
        if (!b.get("name")) { js::Value n2; n2.type = js::Value::STR; n2.str = bk.first; b.obj.push_back({"name", n2}); }
        arr.arr.push_back(b);
      }
      one.obj.push_back({"name", nm});
      one.obj.push_back({"buttons", arr});
      Remote r;
      if (fromJson(one, r)) out.push_back(r);
    }
  } else if (rem && rem->type == js::Value::ARR) {
    for (auto &rv : rem->arr) { Remote r; if (fromJson(rv, r)) out.push_back(r); }
  } else { err = "no remotes in it"; return false; }
  return true;
}

}  // namespace rs
