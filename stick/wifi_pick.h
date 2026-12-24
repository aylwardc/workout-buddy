// wifi_pick.h: the plain rules behind the stick's Wi-Fi networks and its place snapshots, with no Arduino
// in them, so service can test them (hosttest/test_wifi.cpp). net.cpp does the radio work around them.
//

//   on the stick's page, strongest first. A network that just failed is skipped for 2 minutes.
// - What may be added: a name of 1 to 32 bytes, a password of 8 to 63 letters or none (an open network),
//   not home's or the travel router's own name, at most 5.
// - A place snapshot: the access points heard at that moment, each one's hardware address and signal only
//   (never a name), the strongest 12. A network whose name ends in "_nomap" has asked not to be used for
//   finding places (the convention location services follow), so it is left out.
#pragma once
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <algorithm>
#include <string>
#include <vector>

namespace wp {

const int MAX_ADDED = 5;                 
const uint32_t FAIL_SKIP_MS = 120000;    // a network that failed is not tried again for this long
const int PLACE_MAX = 12;                // access points kept in a place snapshot

// The kinds of network the stick knows, in the order it prefers them.
enum Kind : uint8_t { HOME = 0, TRAVEL = 1, ADDED = 2 };

struct Known {
  std::string name;
  Kind kind;
  uint32_t failedAt = 0;   // millis() when joining it last failed (0 = never)
  bool allowed = true;     // false: left out for a test (POST /settings net=added)
};

struct Seen {             // one line of a scan
  std::string name;       // "" for a hidden network
  uint8_t bssid[6];
  int rssi;
};

// Has this known network failed less than 2 minutes ago? (Counts in millis(), which wraps after 49 days:
// the difference is taken as unsigned, so a wrap does no harm.)
inline bool recentlyFailed(const Known &k, uint32_t now) {
  return k.failedAt != 0 && now - k.failedAt < FAIL_SKIP_MS;
}

// The strongest signal heard for a name in a scan (several access points can share one name), or -1000.
inline int bestSignal(const std::vector<Seen> &scan, const std::string &name) {
  int best = -1000;
  for (auto &s : scan)
    if (!name.empty() && s.name == name && s.rssi > best) best = s.rssi;
  return best;
}

// Which known network to join, from a scan: the index into `known`, or -1 when none is in range (or every
// one in range failed in the last 2 minutes). `travelFirst` (a test) puts the travel router before home.
inline int choose(const std::vector<Known> &known, const std::vector<Seen> &scan, uint32_t now, bool travelFirst = false) {
  int best = -1, bestRank = 99, bestSig = -1000;
  for (size_t i = 0; i < known.size(); i++) {
    const Known &k = known[i];
    if (!k.allowed || k.name.empty() || recentlyFailed(k, now)) continue;
    int sig = bestSignal(scan, k.name);
    if (sig <= -1000) continue;
    int rank = k.kind;
    if (travelFirst && k.kind == TRAVEL) rank = -1;
    if (rank < bestRank || (rank == bestRank && sig > bestSig)) { best = (int)i; bestRank = rank; bestSig = sig; }
  }
  return best;
}

// Is `other` a better choice than the network joined now (`cur`)? Only a better kind counts (home over
// the travel router over an added one): the stick does not hop between two added networks for a few dB.
inline bool better(const std::vector<Known> &known, int other, int cur, bool travelFirst = false) {
  if (other < 0 || cur < 0 || other == cur) return false;
  auto rank = [&](int i) { return (travelFirst && known[i].kind == TRAVEL) ? -1 : (int)known[i].kind; };
  return rank(other) < rank(cur);
}

// May this network be added? Returns "" when it may, else the reason in plain words.
inline std::string checkAdd(const std::string &name, const std::string &pass, const std::string &homeName,
                            const std::string &travelName, const std::vector<std::string> &added) {
  if (name.empty()) return "give the network's name";
  if (name.size() > 32) return "a network name is at most 32 letters";
  for (unsigned char c : name) if (c < 32) return "the name has a character that can't be in a network name";
  if (name == homeName) return "home is already built in";
  if (!travelName.empty() && name == travelName) return "the travel router is already built in";
  if (!pass.empty() && (pass.size() < 8 || pass.size() > 63)) return "a Wi-Fi password is 8 to 63 letters (or none for an open network)";
  bool replacing = false;
  for (auto &a : added) if (a == name) replacing = true;
  if (!replacing && (int)added.size() >= MAX_ADDED) return "5 networks are added already: forget one first";
  return "";
}


inline std::string macText(const uint8_t b[6]) {
  char t[18];
  snprintf(t, sizeof t, "%02x:%02x:%02x:%02x:%02x:%02x", b[0], b[1], b[2], b[3], b[4], b[5]);
  return t;
}

inline bool endsWith(const std::string &s, const char *tail) {
  size_t n = strlen(tail);
  return s.size() >= n && s.compare(s.size() - n, n, tail) == 0;
}


// most 12, each access point once, no names. `count` gets how many are in it.
inline std::string placeJson(const std::vector<Seen> &scan, int *count = nullptr) {
  std::vector<Seen> v;
  for (auto &s : scan) {
    if (endsWith(s.name, "_nomap")) continue;
    bool dup = false;
    for (auto &o : v)
      if (!memcmp(o.bssid, s.bssid, 6)) { dup = true; if (s.rssi > o.rssi) o.rssi = s.rssi; }   // heard twice: the stronger
    if (!dup) v.push_back(s);
  }
  std::stable_sort(v.begin(), v.end(), [](const Seen &a, const Seen &b) { return a.rssi > b.rssi; });
  if ((int)v.size() > PLACE_MAX) v.resize(PLACE_MAX);
  std::string out = "[";
  for (size_t i = 0; i < v.size(); i++) {
    char b[48];
    snprintf(b, sizeof b, "%s{\"b\":\"%s\",\"s\":%d}", i ? "," : "", macText(v[i].bssid).c_str(), v[i].rssi);
    out += b;
  }
  out += "]";
  if (count) *count = (int)v.size();
  return out;
}

// The setup network's password: 8 letters from a set with no look-alikes (no 0/o, 1/l/i), so it can be read
// off the screen and typed. `rnd` gives random 32-bit numbers.
template <typename R> std::string setupPassword(R rnd) {
  static const char A[] = "abcdefghjkmnpqrstuvwxyz23456789";
  std::string p;
  for (int i = 0; i < 8; i++) p += A[rnd() % (sizeof A - 1)];
  return p;
}

}  // namespace wp
