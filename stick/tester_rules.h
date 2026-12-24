
// Arduino in them, so service tests them (hosttest/test_tester.cpp):
//   - the folder rule: the only paths of the file area the testers' program may touch (tester_fs.cpp asks it);
//   - the Wi-Fi networks kept (several: home, the gym...), each added through the setup page;
//   - what is signed: a call to the service, the service's answer, an update's offer (front.py does the same);
//   - an update's offer believed or not;
//   - the phone's time zone (the name its browser gives) turned into one the stick knows (tz_table.h).
#pragma once
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <string>
#include <vector>
#include "door_sign.h"
#include "tz_table.h"

namespace tr {

// ------------------------------------------------------------------ the folder rule
// True only for the folder itself or a path inside it: "/wbt", "/wbt/lift", "/wbt/lift/001.bin". Never "/wbtx", never
// a path with "..", "./", "//" or a backslash in it, never anything longer than 63 letters or with a letter outside

inline bool inFolder(const char *path, const char *folder) {
  if (!path || !folder) return false;
  size_t n = strlen(path), f = strlen(folder);
  if (f < 2 || folder[0] != '/' || folder[f - 1] == '/') return false;
  if (n == 0 || n > 63 || path[0] != '/') return false;
  for (size_t i = 0; i < n; i++) {
    unsigned char c = (unsigned char)path[i];
    if (c < 0x21 || c > 0x7e || c == '\\') return false;
    if (c == '/' && i + 1 < n && path[i + 1] == '/') return false;
    if (c == '.' && (i == 0 || path[i - 1] == '/') && (i + 1 == n || path[i + 1] == '/' ||
                                                      (path[i + 1] == '.' && (i + 2 == n || path[i + 2] == '/'))))
      return false;   // "." or ".." as a part
  }
  if (path[n - 1] == '/' && n > 1) return false;
  if (strncmp(path, folder, f) != 0) return false;
  return n == f || path[f] == '/';
}

// ------------------------------------------------------------------ the Wi-Fi networks kept
const int NETS_MAX = 5;
struct Net {
  std::string name, pass;
};
// A name advertised with conflicting security must never trigger an automatic join.
enum class Access { Open, Password, Unsupported, Mixed, Manual };
inline Access mergeAccess(Access a, Access b) { return a == b ? a : Access::Mixed; }
inline std::string checkAccess(Access access, bool hasPassword) {
  if (access == Access::Unsupported) return "This security type is not supported. Choose another network.";
  if (access == Access::Mixed) return "Different security settings for this name. Check the network and scan again.";
  if (access == Access::Password && !hasPassword) return "Enter the Wi-Fi password for this network.";
  if (access == Access::Open && hasPassword) return "This network is open. Leave the password blank.";
  return "";
}
// May this network be kept? "" when it may, else the reason in plain words (shown on the setup page).
inline std::string checkNet(const std::string &name, const std::string &pass) {
  if (name.empty()) return "Choose a network, or type its name.";
  if (name.size() > 32) return "A network name is at most 32 letters.";
  for (unsigned char c : name) if (c < 32 || c == 127) return "The name has a letter that cannot be in a network name.";
  if (!pass.empty() && (pass.size() < 8 || pass.size() > 63))
    return "A Wi-Fi password has 8 to 63 letters (or none, for an open network).";
  for (unsigned char c : pass) if (c < 32 || c == 127) return "The password has a letter that cannot be in a Wi-Fi password.";
  return "";
}
// Keeps a network: newest first; the same name again replaces it (a new password); with NETS_MAX kept already the
// oldest goes (its name in `dropped`). Returns checkNet's words ("" = kept).
inline std::string addNet(std::vector<Net> &nets, const std::string &name, const std::string &pass, std::string *dropped) {
  if (dropped) dropped->clear();
  std::string why = checkNet(name, pass);
  if (!why.empty()) return why;
  for (size_t i = 0; i < nets.size(); i++)
    if (nets[i].name == name) { nets.erase(nets.begin() + i); break; }
  nets.insert(nets.begin(), Net{name, pass});
  while ((int)nets.size() > NETS_MAX) {
    if (dropped) *dropped = nets.back().name;
    nets.pop_back();
  }
  return "";
}
inline bool forgetNet(std::vector<Net> &nets, const std::string &name) {
  for (size_t i = 0; i < nets.size(); i++)
    if (nets[i].name == name) { nets.erase(nets.begin() + i); return true; }
  return false;
}
// A network that joined is moved to the front (tried first next time).
inline void joinedNet(std::vector<Net> &nets, const std::string &name) {
  for (size_t i = 1; i < nets.size(); i++)
    if (nets[i].name == name) { Net n = nets[i]; nets.erase(nets.begin() + i); nets.insert(nets.begin(), n); return; }
}

// ------------------------------------------------------------------ what is signed
// The key is the 64 hex letters the service gave at pairing; every HMAC is keyed with the 32 bytes they spell.
inline bool keyBytes(const std::string &hex64, uint8_t out[32]) { return ds::unhex(hex64, out, 32); }

// A call: X-Sign = hex HMAC-SHA256(key, X-Time + "\n" + what), `what` being the raw body (a POST) or the path with its
// query (a GET). As testers/pairing.py checks it.
inline std::string signCall(const uint8_t key[32], const std::string &xtime, const void *what, size_t n) {
  ds::Hmac h;
  h.begin(key, 32);
  h.add(xtime);
  h.add("\n", 1);
  h.add(what, n);
  uint8_t d[32];
  h.finish(d);
  return ds::hex(d, 32);
}

// The service's answer to a signed call carries X-Time (its clock, seconds) and X-Reply-Sign = hex HMAC-SHA256(key,
// "wb-reply\n" + the call's X-Sign + "\n" + X-Time + "\n" + the HTTP status + "\n" + the answer's body). Tied to that
// one call, so an answer cannot be replayed or moved to another call; the stick takes the time from it only then.
inline std::string signReply(const uint8_t key[32], const std::string &callSign, const std::string &xtime, int status,
                             const void *body, size_t n) {
  ds::Hmac h;
  h.begin(key, 32);
  std::string head = "wb-reply\n" + callSign + "\n" + xtime + "\n" + std::to_string(status) + "\n";
  h.add(head);
  h.add(body, n);
  uint8_t d[32];
  h.finish(d);
  return ds::hex(d, 32);
}
inline bool digitsOnly(const std::string &s, size_t maxLen) {
  if (s.empty() || s.size() > maxLen) return false;
  for (char c : s) if (c < '0' || c > '9') return false;
  return true;
}
inline bool replyGood(const uint8_t key[32], const std::string &callSign, const std::string &xtime, int status,
                      const void *body, size_t n, const std::string &given) {
  std::string g = given;
  for (auto &c : g) if (c >= 'A' && c <= 'F') c = c - 'A' + 'a';
  return digitsOnly(xtime, 12) && ds::isHex(g, 64) && ds::same(g, signReply(key, callSign, xtime, status, body, n));
}

// ------------------------------------------------------------------ an update's offer

inline bool versionOk(const std::string &v) {
  if (v.size() != 13 || v[8] != '-') return false;
  for (size_t i = 0; i < v.size(); i++) if (i != 8 && (v[i] < '0' || v[i] > '9')) return false;
  return true;
}
// sig = hex HMAC-SHA256(key, "wb-offer\n" + stick id + "\n" + version + "\n" + size + "\n" + sha256): made by the
// service with the asking stick's own key, so an offer is for that stick only.
inline std::string offerMessage(const std::string &stickId, const std::string &version, uint32_t size, const std::string &sha) {
  return "wb-offer\n" + stickId + "\n" + version + "\n" + std::to_string(size) + "\n" + sha;
}
struct Offer {
  std::string version, sha, sig;
  uint32_t size = 0;
};
enum Verdict { OFFER_NONE, OFFER_SAME, OFFER_BAD, OFFER_TAKE };
inline Verdict judgeOffer(const uint8_t key[32], const std::string &stickId, const Offer &o, const std::string &running,
                          uint32_t slotBytes) {
  if (o.version.empty() && o.sha.empty() && o.sig.empty()) return OFFER_NONE;
  if (!versionOk(o.version) || !ds::isHex(o.sha, 64) || !ds::isHex(o.sig, 64) || o.size < 65536 || o.size > slotBytes)
    return OFFER_BAD;
  if (!ds::same(o.sig, ds::hmacHex(key, 32, offerMessage(stickId, o.version, o.size, o.sha)))) return OFFER_BAD;
  if (o.version == running) return OFFER_SAME;
  return OFFER_TAKE;
}
// A piece of the program asked for: at most PIECE_MAX bytes, inside the offer, in order.
const uint32_t PIECE_MAX = 32768;
inline uint32_t pieceLen(uint32_t got, uint32_t size) {
  if (got >= size) return 0;
  uint32_t left = size - got;
  return left < PIECE_MAX ? left : PIECE_MAX;
}

// ------------------------------------------------------------------ the phone's time zone
// What a zone name may hold to be kept and sent to the service ("America/Indiana/Indianapolis", "Etc/GMT+5").
inline bool zoneNameOk(const std::string &z) {
  if (z.empty() || z.size() > 47 || z[0] == '/' || z.back() == '/') return false;
  int parts = 1;
  for (size_t i = 0; i < z.size(); i++) {
    char c = z[i];
    bool ok = (c >= 'A' && c <= 'Z') || (c >= 'a' && c <= 'z') || (c >= '0' && c <= '9') || c == '_' || c == '-' ||
              c == '+' || c == '/';
    if (!ok) return false;
    if (c == '/') { if (z[i + 1] == '/') return false; parts++; }
  }
  return parts <= 3 && z.find("..") == std::string::npos;
}
// The testers' zones are tz_table.h's, the one table both programs use (since 2026-12-13; it has the corrections of
// tzdata 2026f that this file used to add on its own). Checked against service's own time zone database for November
// 2026 to the end of 2027 by hosttest/test_tester.cpp.
const int ZONES_MAX = tz::ZONE_COUNT;
inline int zoneCount() { return tz::ZONE_COUNT; }
inline const char *zoneNameAt(int i) { return i >= 0 && i < tz::ZONE_COUNT ? tz::ZONES[i].name : nullptr; }
// The rule for one of the zones, or nullptr (a rule string is never a zone here, unlike tz::ruleFor).
inline const char *zoneRule(const char *name) {
  if (!name) return nullptr;
  for (int i = 0; i < tz::ZONE_COUNT; i++) if (!strcmp(tz::ZONES[i].name, name)) return tz::ZONES[i].rule;
  return nullptr;
}

// Names a browser may give that keep the same clock as one of the testers' zones (the same offset and the same summer
// time rule from November 2026 to the end of 2027). The stick carries only its own rules, so these are how a phone's zone becomes the
// stick's. `told`: for an old name (US/Pacific, Asia/Calcutta), the name the service is told (a time zone database
// may no longer carry the old one); nullptr: the service is told the name as given.
struct Alias { const char *name, *zone, *told; };
static const Alias ALIASES[] = {
  {"US/Pacific", "America/Los_Angeles", "America/Los_Angeles"}, {"PST8PDT", "America/Los_Angeles", "America/Los_Angeles"}, {"America/Tijuana", "America/Los_Angeles", nullptr},
  {"US/Mountain", "America/Denver", "America/Denver"}, {"MST7MDT", "America/Denver", "America/Denver"}, {"America/Boise", "America/Denver", nullptr},
  {"America/Ciudad_Juarez", "America/Denver", nullptr},
  {"US/Arizona", "America/Phoenix", "America/Phoenix"}, {"America/Hermosillo", "America/Phoenix", nullptr}, {"America/Creston", "America/Phoenix", nullptr},
  {"US/Central", "America/Chicago", "America/Chicago"}, {"CST6CDT", "America/Chicago", "America/Chicago"},
  {"America/Indiana/Knox", "America/Chicago", nullptr}, {"America/Menominee", "America/Chicago", nullptr},
  {"America/North_Dakota/Center", "America/Chicago", nullptr}, {"America/Matamoros", "America/Chicago", nullptr},
  {"US/Eastern", "America/New_York", "America/New_York"}, {"EST5EDT", "America/New_York", "America/New_York"}, {"America/Detroit", "America/New_York", nullptr},
  {"America/Indiana/Indianapolis", "America/New_York", nullptr}, {"America/Indianapolis", "America/New_York", "America/Indiana/Indianapolis"},
  {"America/Kentucky/Louisville", "America/New_York", nullptr}, {"America/Louisville", "America/New_York", "America/Kentucky/Louisville"},
  {"America/Nassau", "America/New_York", nullptr}, {"America/Montreal", "America/Toronto", "America/Toronto"},
  {"US/Alaska", "America/Anchorage", "America/Anchorage"}, {"America/Juneau", "America/Anchorage", nullptr}, {"America/Sitka", "America/Anchorage", nullptr},
  {"America/Nome", "America/Anchorage", nullptr}, {"America/Yakutat", "America/Anchorage", nullptr},
  {"US/Hawaii", "Pacific/Honolulu", "Pacific/Honolulu"},
  {"America/Moncton", "America/Halifax", nullptr}, {"America/Glace_Bay", "America/Halifax", nullptr},
  {"America/Goose_Bay", "America/Halifax", nullptr}, {"Atlantic/Bermuda", "America/Halifax", nullptr},
  {"America/Regina", "America/Mexico_City", nullptr}, {"America/Monterrey", "America/Mexico_City", nullptr},
  {"America/Merida", "America/Mexico_City", nullptr}, {"America/Guatemala", "America/Mexico_City", nullptr},
  {"America/Costa_Rica", "America/Mexico_City", nullptr}, {"America/El_Salvador", "America/Mexico_City", nullptr},
  {"America/Tegucigalpa", "America/Mexico_City", nullptr}, {"America/Managua", "America/Mexico_City", nullptr},
  {"America/Belize", "America/Mexico_City", nullptr},
  {"Etc/UTC", "UTC", "UTC"}, {"Etc/GMT", "UTC", "UTC"}, {"GMT", "UTC", "UTC"}, {"Etc/Universal", "UTC", "UTC"}, {"Etc/Zulu", "UTC", "UTC"},
  {"Europe/Jersey", "Europe/London", nullptr}, {"Europe/Guernsey", "Europe/London", nullptr}, {"Europe/Isle_of_Man", "Europe/London", nullptr},
  {"GB", "Europe/London", "Europe/London"}, {"Atlantic/Canary", "Europe/Lisbon", nullptr}, {"Atlantic/Faroe", "Europe/Lisbon", nullptr},
  {"Atlantic/Madeira", "Europe/Lisbon", nullptr},
  {"Europe/Brussels", "Europe/Paris", nullptr}, {"Europe/Vienna", "Europe/Paris", nullptr}, {"Europe/Zurich", "Europe/Paris", nullptr},
  {"Europe/Stockholm", "Europe/Paris", nullptr}, {"Europe/Oslo", "Europe/Paris", nullptr}, {"Europe/Copenhagen", "Europe/Paris", nullptr},
  {"Europe/Prague", "Europe/Paris", nullptr}, {"Europe/Warsaw", "Europe/Paris", nullptr}, {"Europe/Budapest", "Europe/Paris", nullptr},
  {"Europe/Belgrade", "Europe/Paris", nullptr}, {"Europe/Luxembourg", "Europe/Paris", nullptr}, {"Europe/Monaco", "Europe/Paris", nullptr},
  {"Europe/Malta", "Europe/Paris", nullptr}, {"Europe/Ljubljana", "Europe/Paris", nullptr}, {"Europe/Zagreb", "Europe/Paris", nullptr},
  {"Europe/Bratislava", "Europe/Paris", nullptr}, {"Europe/Andorra", "Europe/Paris", nullptr}, {"Europe/Gibraltar", "Europe/Paris", nullptr},
  {"Europe/Tirane", "Europe/Paris", nullptr}, {"Europe/Sarajevo", "Europe/Paris", nullptr}, {"Europe/Skopje", "Europe/Paris", nullptr},
  {"Europe/Podgorica", "Europe/Paris", nullptr}, {"Europe/Vaduz", "Europe/Paris", nullptr}, {"Africa/Ceuta", "Europe/Paris", nullptr},
  {"Europe/Helsinki", "Europe/Athens", nullptr}, {"Europe/Bucharest", "Europe/Athens", nullptr}, {"Europe/Sofia", "Europe/Athens", nullptr},
  {"Europe/Riga", "Europe/Athens", nullptr}, {"Europe/Tallinn", "Europe/Athens", nullptr}, {"Europe/Vilnius", "Europe/Athens", nullptr},
  {"Europe/Kyiv", "Europe/Athens", nullptr}, {"Europe/Kiev", "Europe/Athens", "Europe/Kyiv"}, {"Asia/Nicosia", "Europe/Athens", nullptr},
  {"Asia/Calcutta", "Asia/Kolkata", "Asia/Kolkata"},
  {"Asia/Hong_Kong", "Asia/Shanghai", nullptr}, {"Asia/Taipei", "Asia/Shanghai", nullptr}, {"Asia/Singapore", "Asia/Shanghai", nullptr},
  {"Asia/Kuala_Lumpur", "Asia/Shanghai", nullptr}, {"Asia/Manila", "Asia/Shanghai", nullptr}, {"Australia/Perth", "Asia/Shanghai", nullptr},
  {"PRC", "Asia/Shanghai", "Asia/Shanghai"}, {"Asia/Seoul", "Asia/Tokyo", nullptr},
  {"Australia/Melbourne", "Australia/Sydney", nullptr}, {"Australia/Hobart", "Australia/Sydney", nullptr},
  {"Australia/Canberra", "Australia/Sydney", "Australia/Sydney"}, {"NZ", "Pacific/Auckland", "Pacific/Auckland"},
};
// The testers' zone a browser's name keeps the same clock as, or nullptr when the stick does not know it (the stick
// then asks for it in Settings > Time zone). A rule string is never taken from a browser.
inline const char *zoneForBrowser(const char *name) {
  if (!name || !zoneNameOk(name)) return nullptr;
  for (int i = 0; i < zoneCount(); i++)
    if (!strcmp(zoneNameAt(i), name)) return zoneNameAt(i);
  for (const Alias &a : ALIASES)
    if (!strcmp(a.name, name)) return a.zone;
  return nullptr;
}
// The name the service is told for a browser's name: the zone's own name for an old name of it, else as given (the
// service checks it against its own database), or nullptr when it is not a zone name at all.
inline const char *serviceZone(const char *name) {
  if (!name || !zoneNameOk(name)) return nullptr;
  for (const Alias &a : ALIASES)
    if (a.told && !strcmp(a.name, name)) return a.told;
  return name;
}

}  // namespace tr
