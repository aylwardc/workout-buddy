#pragma once
#include <Arduino.h>

void relayEnable(bool enable);
void relayLift(bool opened);
bool relayAuto();
bool relaySetAuto(bool enable);
bool relayPairing();
bool relayEnabled();
bool relayReady();
String relayStatus();
void relayWork();
bool relayRequest(const String &headers, const uint8_t *body, size_t len, uint32_t timeout,
                  int &code, String &xt, String &sig, String &answer);
