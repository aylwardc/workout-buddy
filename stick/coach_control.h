#pragma once
#include "json_mini.h"

namespace coach {
inline unsigned remaining(uint32_t now, uint32_t opened) {
  uint32_t elapsed = now - opened;
  return elapsed < 300000 ? (300000 - elapsed + 999) / 1000 : 0;
}
// A standing grant never authorizes an update or calibration, even with a local window open.
inline bool routine(const std::string &action) {
  return action == "sync_device" || action == "configure_device" || action == "scan_networks" ||
         action == "set_wifi" || action == "set_bluetooth" || action == "restart_wifi" || action == "start_wifi_setup";
}
inline bool radioHold(uint32_t now, uint32_t since, bool standing, bool window, uint32_t limit) {
  return (standing || window) && now - since < limit;
}
inline bool tryDirect(bool linked, bool joined, uint32_t now, uint32_t retryAt) {
  return !linked || (joined && (!retryAt || (int32_t)(now - retryAt) >= 0));
}
// Choose a different private address block from the uplink and the DNS server.
inline int hotspotBlock(int station, int resolver) {
  if (station != 192 && resolver != 192) return 192;
  if (station != 172 && resolver != 172) return 172;
  return 10;
}
inline bool alert(const std::string &action) {
  return action == "wake_screen" || action == "show_message" || action == "find_device";
}
inline bool validMessage(const std::string &s) {
  if (s.empty() || s.size() > 48 || s.find_first_not_of(' ') == std::string::npos) return false;
  for (unsigned char c : s) if (c < 32 || c > 126) return false;
  return true;
}
inline unsigned left(uint32_t now, uint32_t until) {
  return until && (int32_t)(until - now) > 0 ? (until - now + 999) / 1000 : 0;
}
inline unsigned interval(bool plugged, bool workout, bool timed, bool relayOnly) {
  if (timed) return 10;
  if (relayOnly) return 15;
  if (plugged) return 3;
  return workout ? 5 : 30;
}
enum Step { NONE, RECEIVE, RUN };
struct Receipt {
  std::string id, result;
  Step accept(const js::Value &msg, uint32_t elapsed) {
    auto next = msg.getStr("id");
    double ttl = msg.getNum("ttl");
    if (next.size() != 16 || next.find_first_not_of("0123456789abcdef") != std::string::npos ||
        !(ttl > 0 && ttl <= 90 && elapsed < ttl * 1000)) return NONE;
    if (msg.getStr("state") == "queued" && next != id) {
      id = next;
      result = "received";
      return RECEIVE;
    }
    if (msg.getStr("state") != "received" || next != id || result != "received") return NONE;
    return RUN;
  }
};
}
