// One locally enabled, passkey-authenticated phone. Only the network task
// starts/stops BLE. The phone transports signed messages, never the device key.
#include "config.h"
#include "tester_relay.h"
#include "tester.h"
#include "shared.h"
#include "relay_frame.h"
#include "json_mini.h"
#include "lift.h"
#include <BLE.h>
#include <esp_heap_caps.h>
#include <esp_random.h>
#include <atomic>

// Arduino ships the NimBLE host precompiled. Keep the library's task handle,
// affinity and shutdown path. Both tester builds wrap this FreeRTOS call.
extern "C" decltype(xTaskCreatePinnedToCore) __real_xTaskCreatePinnedToCore;
extern "C" BaseType_t __wrap_xTaskCreatePinnedToCore(TaskFunction_t task, const char *name,
    uint32_t bytes, void *arg, UBaseType_t priority, TaskHandle_t *handle, BaseType_t core) {
  return __real_xTaskCreatePinnedToCore(task, name, relay::stackBytes(name, bytes), arg, priority, handle, core);
}

namespace {
constexpr uint16_t NONE = 0xffff;
constexpr size_t CAP = 16384 + 256;
BLEServer server;
BLECharacteristic outgoing, incoming;
std::atomic<bool> wanted(false), running(false), ready(false);
std::atomic<uint16_t> peer(NONE), packet(20);
std::atomic<uint32_t> pin(0);
uint32_t started, lastLinked;
std::atomic<uint32_t> liftOpened{0};
uint8_t *buf;
relay::Response response;
SemaphoreHandle_t mx;
struct Guard {
  Guard() { xSemaphoreTake(mx, portMAX_DELAY); }
  ~Guard() { xSemaphoreGive(mx); }
};

void stop() {
  ready = false;
  running = false;
  peer = NONE;
  pin = 0;
  server.resetCallbacks();
  BLE.getSecurity().resetCallbacks();
  BLE.end(false);
}

bool start() {
  if (!mx) mx = xSemaphoreCreateMutex();
  if (!buf) buf = (uint8_t*)heap_caps_malloc(CAP, MALLOC_CAP_SPIRAM);
  // NimBLE aborts if the host task cannot be created. Check internal RAM
  // before bringing up the controller. Free PSRAM cannot hold that task.
  const uint32_t caps = MALLOC_CAP_INTERNAL | MALLOC_CAP_8BIT;
  if (!mx || !buf || !relay::canStart(heap_caps_get_free_size(caps),
                                      heap_caps_get_largest_free_block(caps))) return false;
  if (!BLE.begin("Workout Buddy")) return false;
  // Give the relay its own static random address so an old keyboard bond
  // cannot occupy its single connection. The earlier Phone link used 0x5A.
  uint8_t addr[6];
  memcpy(addr, BLE.getAddress().data(), sizeof addr);
  addr[0] ^= 0xA5;
  addr[5] |= 0xC0;
  if (!BLE.setOwnAddress(BTAddress(addr, BTAddress::Type::Random)) ||
      !BLE.setOwnAddressType(BTAddress::Type::Random)) {
    BLE.end(false);
    return false;
  }
  BLESecurity sec = BLE.getSecurity();
  sec.setIOCapability(BLEIOCapability::DisplayOnly);
  sec.setAuthenticationMode(false, true, true);
  sec.setRandomPassKey();
  sec.regenPassKeyOnConnect(true);
  sec.onPassKeyDisplay([](const BLEConnInfo &c, uint32_t n) {
    if (c.getHandle() == peer) pin = n+1;
  });
  server = BLE.createServer();
  if (!server) { BLE.getSecurity().resetCallbacks(); BLE.end(false); return false; }
  server.advertiseOnDisconnect(true);
  server.onConnect([](BLEServer &s, const BLEConnInfo &c) {
    if (peer != NONE) { s.disconnect(c.getHandle()); return; }
    packet = 20;
    ready = false;
    peer = c.getHandle();
  });
  server.onDisconnect([](BLEServer &, const BLEConnInfo &c, uint8_t) {
    if (c.getHandle() == peer) { ready = false; peer = NONE; pin = 0; }
  });
  server.onMtuChanged([](BLEServer &, const BLEConnInfo &c, uint16_t n) {
    if (c.getHandle() == peer && n >= 23) packet = n > 247 ? 244 : n-3;
  });
  auto service = server.createService(BLEUUID("b41a0000-2d32-46a6-9011-90d28ab5202b"));
  if (!service) { stop(); return false; }
  incoming = service.createCharacteristic(BLEUUID("b41a0001-2d32-46a6-9011-90d28ab5202b"),
                                           BLEProperty::Write, BLEPermission::WriteAuthenticated);
  outgoing = service.createCharacteristic(BLEUUID("b41a0002-2d32-46a6-9011-90d28ab5202b"),
                                           BLEProperty::Notify, BLEPermission::None);
  if (!incoming || !outgoing) { stop(); return false; }
  incoming.onWrite([](BLECharacteristic &ch, const BLEConnInfo &c) {
    if (!wanted || peer != c.getHandle() || !c.isEncrypted() || !c.isAuthenticated()) return;
    size_t n = 0;
    auto p = ch.getValue(&n);
    if (n == 1 && p[0] == 1) { pin = 0; ready = true; return; }
    Guard lock;
    if (ready) response.take(p, n, buf, CAP);
  });
  server.start();
  auto adv = BLE.getAdvertising();
  adv.addServiceUUID(BLEUUID("b41a0000-2d32-46a6-9011-90d28ab5202b"));
  adv.setScanResponse(true);
  if (!adv.start()) { stop(); return false; }
  started = lastLinked = millis();
  running = true;
  return true;
}
}

void relayEnable(bool enable) { liftOpened = 0; wanted = enable; }
void relayLift(bool opened) {
  liftOpened = opened && relayAuto() && !relayEnabled() ? (millis() | 1u) : 0;
}
bool relayPairing() { return pin != 0; }
bool relayEnabled() { return wanted || running; }
bool relayReady() { return wanted && ready; }
String relayStatus() {
  uint32_t n = pin;
  if (n) { char s[16]; snprintf(s, sizeof s, "%06lu", (unsigned long)n-1); return s; }
  return relayReady() ? "Linked" : running ? "Waiting" : wanted ? "Starting" : "Off";
}
void relayWork() {
  if (liftBusy()) return;
  // USB bench diagnostics. Never include pairing, network or workout data.
  static uint32_t lastHeap;
  if (Serial && millis() - lastHeap >= 10000) {
    lastHeap = millis();
    const uint32_t caps = MALLOC_CAP_INTERNAL | MALLOC_CAP_8BIT;
    Serial.printf("Relay RAM free=%u largest=%u active=%u\n", heap_caps_get_free_size(caps),
                  heap_caps_get_largest_free_block(caps), unsigned(running.load()));
  }
  uint32_t opened = liftOpened;
  if (opened && !portalActive() && paired() && relayAuto()) {
    // Once Wi-Fi has proved itself, a later sleep must not start Bluetooth.
    bool direct = wifiVerified();
    bool startPhone = relay::autoDue((millis() | 1u) - opened, wifiUp(), direct);
    if ((direct || startPhone) && liftOpened.compare_exchange_strong(opened, 0) && startPhone)
      wanted = true;
  }
  if (relayReady()) lastLinked = millis();
  if (running && (!paired() || millis() - started >= 7200000UL ||
                  (!relayReady() && millis() - lastLinked >= 300000UL))) wanted = false;
  if (running && !wanted) stop();
  if (!running && wanted && (!paired() || !start())) wanted = false;
}

bool relayRequest(const String &headers, const uint8_t *body, size_t len, uint32_t timeout,
                  int &code, String &xt, String &sig, String &answer) {
  if (portalActive() || !relayReady()) return false;
  uint32_t t0 = millis(), id = esp_random() | 1;
  uint16_t handle = peer;
  {
    Guard lock;
    response = {};
    response.id = id;
  }
  uint8_t frame[244];
  size_t at = 0, total = headers.length() + len;
  relay::put(frame, id);
  while (relayReady() && handle == peer && millis() - t0 < timeout && !liftBusy() && !portalActive()) {
    if (at < total) {
      size_t n = min(total - at, size_t(packet.load() - 8));
      relay::put(frame+4, at | (at+n == total ? 0x80000000u : 0));
      for (size_t i = 0; i < n; i++)
        frame[i+8] = at+i < headers.length() ? headers[at+i] : body[at+i-headers.length()];
      if (outgoing.notify(handle, frame, n+8)) at += n;
      delay(2);
    } else {
      delay(10);
      Guard lock;
      if (!response.done) continue;
      auto end = (uint8_t*)memchr(buf, '\n', response.used);
      js::Value v;
      if (!end || end-buf > 255 || !js::parse((const char*)buf, end-buf, v)) return false;
      code = (int)v.getNum("code");
      xt = v.getStr("time").c_str();
      sig = v.getStr("sig").c_str();
      size_t size = response.used - (end-buf) - 1;
      if (code < 100 || code > 599 || size > 16384) return false;
      answer.concat((const char*)end+1, size);
      return answer.length() == size;
    }
  }
  // A vanished page can leave a GATT connection that never replies.
  // Free the single peer slot and advertise again. Local interruptions
  // (a set starting, Wi-Fi setup) keep the existing link intact.
  if (handle == peer && relayReady() && !portalActive() && !liftBusy() && millis() - t0 >= timeout) {
    ready = false;
    server.disconnect(handle);
  }
  return false;
}
