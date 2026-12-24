#pragma once
#include <stdint.h>
#include <stddef.h>
#include <string.h>

// Each GATT frame starts with two little-endian uint32s. The high bit
// of the absolute byte offset ends a message. No partial HTTP replies.
namespace relay {
// The prebuilt BLE host can overflow its 4 KiB stack when it removes a
// previous pairing from NVS. Keep larger SDK stacks and other tasks intact.
inline uint32_t stackBytes(const char *name, uint32_t requested) {
  return requested < 8192 && name && !strcmp(name, "nimble_host") ? 8192 : requested;
}
// StickS3 measurements put Bluetooth startup near 99 KB. Leave room for
// the host stack and Wi-Fi traffic and reject a badly fragmented heap.
inline bool canStart(size_t freeBytes, size_t largestBlock) {
  return freeBytes >= 108 * 1024 && largestBlock >= 16 * 1024;
}
// Give a saved network time to join, and a joined network time to prove
// access. Only an explicit Lift opening can arm one automatic session.
inline bool autoDue(uint32_t elapsed, bool joined, bool verified) {
  return !verified && elapsed >= (joined ? 20000u : 6000u);
}
inline uint32_t retryDelay(unsigned failures) {
  return failures == 1 ? 10000u : failures == 2 ? 30000u : 120000u;
}
inline void put(uint8_t *p, uint32_t x) {
  for (int i = 0; i < 4; i++) p[i] = (uint8_t)(x >> (8*i));
}
inline uint32_t get(const uint8_t *p) {
  return p[0] | (uint32_t(p[1]) << 8) | (uint32_t(p[2]) << 16) | (uint32_t(p[3]) << 24);
}
struct Response {
  uint32_t id = 0;
  size_t used = 0;
  bool done = false;
  bool take(const uint8_t *p, size_t n, uint8_t *out, size_t cap) {
    if (!id || done || n <= 8 || get(p) != id || n - 8 > cap - used) return false;
    uint32_t at = get(p+4);
    if ((at & 0x7fffffff) != used) return false;
    memcpy(out + used, p+8, n-8);
    used += n-8;
    done = (at >> 31) != 0;
    return true;
  }
};
}
