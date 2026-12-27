// audio.cpp: the speaker and the microphone (never both on: they share the sound chip's wires), the sound
// machine's player and the alarm tones.
//
// How the work is split, so a long sound never starves the screen and buttons:
//   - The main loop decides what the sound chip is used for right now (speaker, microphone, or neither)
//     and does every M5.Speaker / M5.Mic begin and end itself (those talk to the power chip).
//   - A small task of its own (the "sound task") makes samples in blocks of 2048 (93 ms) with the plain
//     code in sound_gen.h and hands each block to M5Unified's speaker queue with playRaw(...,
//     stop_current_sound = false). That queue holds one block playing and one waiting
//     (isPlaying(channel) == 2 means full), so the task tops it up whenever it drops below 2 and sleeps
//     5 ms otherwise. Four buffers are used in turn, so a buffer is never refilled while the speaker
//     still reads it.
//   - A lock (audioMutex) is held by the sound task around each hand-over and by the main loop around
//     switching the speaker on or off, so a block is never queued while the speaker is being switched.
//
// Vendor's rules followed: microphone and speaker never on together; nothing is played until about 1 s
// after M5.Speaker.begin(); on battery the volume is capped (sg::BATTERY_VOLUME_CAP); the speaker (and with
// it the amplifier) is switched off while infrared is being received (gNeedQuiet).
#include <M5Unified.h>
#include "shared.h"
#include "lift.h"

volatile bool gNeedQuiet = false;

enum Use : uint8_t { USE_NONE, USE_SPEAKER, USE_MIC };
static volatile Use use = USE_NONE;
static volatile uint32_t speakerReadyAt = 0;   // millis() from which sound may be queued
static SemaphoreHandle_t audioMutex;

// what should be heard (written by the main loop or the web task under gLock; read by the sound task)
static volatile bool sndOn = false;
static volatile uint32_t sndEndMs = 0;      // 0 = no timer
static volatile bool toneOn = false;
static volatile uint8_t toneKind = sg::CHIME;
static volatile uint32_t toneStartMs = 0, toneEndMs = 0;
static volatile bool toneRamp = false;
static volatile int toneVol = 10;            // 1..10: alarm tones at full volume, the Lift app's cues lower
static volatile uint32_t toneFirstMs = 0;    // when the current tone's first block went to the speaker (0 = not yet)
static volatile bool micWanted = false;
static volatile uint32_t lastSoundMs = 0;   // the sound task last queued something

const int BLOCK = 2048;
const int CH = 0;   // the speaker channel used

// ------------------------------------------------------------------ what the rest of the program calls
SoundState soundState() {
  SoundState s;
  s.playing = sndOn;
  s.sound = S.sound;
  s.volume = S.volume;
  s.minutes = TIMER_MINUTES[S.timerIdx];
  s.leftS = (sndOn && sndEndMs) ? (int32_t)((sndEndMs - millis()) / 1000) : 0;
  if (s.leftS < 0) s.leftS = 0;
  return s;
}

void soundPlay() {
  uint16_t m = TIMER_MINUTES[S.timerIdx];
  uint32_t end = m ? millis() + m * 60000UL : 0;
  if (m && !end) end = 1;
  sndEndMs = end;
  sndOn = true;
}
void soundStop() { sndOn = false; }
void soundChanged() {}   // the sound task follows S.sound at its next block; the volume in audioLoop

void tonePlay(uint8_t tone, uint32_t ms, bool ramp) {
  toneKind = tone % sg::TONE_COUNT;
  toneStartMs = millis();
  toneEndMs = ms ? millis() + ms : 0;
  toneRamp = ramp;
  toneVol = 10;
  toneFirstMs = 0;
  toneOn = true;
}
void cuePlay(uint8_t cue, uint32_t ms, int volume) {
  toneKind = cue;
  toneStartMs = millis();
  toneEndMs = millis() + ms;
  toneRamp = false;
  toneVol = volume < 1 ? 1 : volume > 10 ? 10 : volume;
  toneFirstMs = 0;
  toneOn = true;
}
uint32_t toneHeardMs() { return toneOn ? toneFirstMs : 0; }
void toneStop() { toneOn = false; }
bool toneActive() { return toneOn; }
void micWant(bool on) { micWanted = on; }
MicTune gMicTune = {MIC_PGA, MIC_ADC_VOL, MIC_MAGNIFICATION, MIC_OVERSAMPLING};
static uint32_t micBeginMs = 0, micOnSince = 0;
static int micRegsOk = -1;
uint32_t micOnMs() { return use == USE_MIC ? millis() - micOnSince : 0; }
String micJson() {
  return String("{\"pga\":") + gMicTune.pga + ",\"vol\":" + gMicTune.vol + ",\"mag\":" + gMicTune.mag + ",\"os\":" + gMicTune.os +
         ",\"on\":" + (use == USE_MIC ? "true" : "false") + ",\"begin_ms\":" + micBeginMs + ",\"regs_ok\":" + micRegsOk +
         ",\"on_for_ms\":" + (use == USE_MIC ? millis() - micOnSince : 0) + "}";
}
bool micReady() { return use == USE_MIC && M5.Mic.isRunning(); }

// ------------------------------------------------------------------ the sound task
static int16_t *bufs[4];

static void soundTask(void *) {
  sg::NoiseGen noise;
  sg::ToneGen tone;
  int curSound = -1, curTone = -1;
  uint32_t curToneStart = 0;
  float gain = 0;   // gain at the end of the last block
  int bi = 0;
  for (;;) {
    bool heard = false;
    if (use == USE_SPEAKER && (int32_t)(millis() - speakerReadyAt) >= 0) {
      xSemaphoreTake(audioMutex, portMAX_DELAY);
      if (use == USE_SPEAKER && M5.Speaker.isPlaying(CH) < 2) {
        uint32_t now = millis();
        bool t = toneOn;
        bool n = !t && sndOn && !micWanted && !gNeedQuiet;
        float target = 0;
        int16_t *buf = bufs[bi];
        if (t) {
          if (curTone != toneKind || curToneStart != toneStartMs) {
            tone.reset((sg::Tone)toneKind);
            curTone = toneKind;
            curToneStart = toneStartMs;
            gain = 0;
          }
          target = toneRamp ? sg::alarmRamp(now - toneStartMs) : 0.9f;
          tone.fill(buf, BLOCK, gain, target);
          curSound = -1;
        } else {
          if (curSound != S.sound) {   // a different sound: start it fresh, fading in
            noise.reset((sg::Sound)S.sound, esp_random() | 1);
            curSound = S.sound;
            gain = 0;
          }
          if (n) {
            int64_t left = sndEndMs ? (int64_t)(int32_t)(sndEndMs - now) : -1;
            if (left == 0) left = 1;
            target = sg::timerGain(left < 0 && sndEndMs ? 0 : left);
          }
          noise.fill(buf, BLOCK, gain, target);
          curTone = -1;
        }
        if (gain > 0.0005f || target > 0.0005f) {   // stopping: one last block fades to silence, then nothing
          M5.Speaker.playRaw(buf, BLOCK, sg::RATE, false, 1, CH, false);
          if (t && !toneFirstMs) { toneFirstMs = now; if (!toneFirstMs) toneFirstMs = 1; }
          bi = (bi + 1) % 4;
          lastSoundMs = now;
          heard = true;
        }
        gain = target;
      }
      xSemaphoreGive(audioMutex);
    } else {
      gain = 0;
      curSound = -1;
    }
    vTaskDelay(pdMS_TO_TICKS(heard ? 2 : 5));
  }
}

void audioBegin() {
  audioMutex = xSemaphoreCreateMutex();
  for (int i = 0; i < 4; i++) bufs[i] = (int16_t *)heap_caps_malloc(BLOCK * 2, MALLOC_CAP_INTERNAL | MALLOC_CAP_8BIT);
  M5.Speaker.end();   // start with the sound chip unused (M5.begin may have started the speaker)
  M5.Mic.end();
  auto mc = M5.Mic.config();
  mc.sample_rate = NOTE_RATE;
  mc.magnification = MIC_MAGNIFICATION;
  mc.over_sampling = MIC_OVERSAMPLING;
  mc.noise_filter_level = 0;
  M5.Mic.config(mc);
  // Core 1 with the main loop, one step above it: it needs only a few milliseconds every 93 ms.
  xTaskCreatePinnedToCore(soundTask, "sound", 4096, nullptr, 3, nullptr, 1);
}

// ------------------------------------------------------------------ main loop: what the chip is used for
static uint8_t appliedGain = 0;
static void switchTo(Use u) {
  xSemaphoreTake(audioMutex, portMAX_DELAY);
  if (use == USE_SPEAKER) { M5.Speaker.stop(); M5.Speaker.end(); }   // end() also switches the amplifier off
  if (use == USE_MIC) M5.Mic.end();
  use = USE_NONE;
  if (u == USE_SPEAKER) {
    auto sc = M5.Speaker.config();
    sc.magnification = S.speakerGain;   // M5Unified sets 1 for this stick; 16 would be full output
    M5.Speaker.config(sc);
    appliedGain = S.speakerGain;
    if (M5.Speaker.begin()) {
      use = USE_SPEAKER;
      speakerReadyAt = millis() + 1000;   // the chip needs about a second before the first sound
      lastSoundMs = millis();
    }
  } else if (u == USE_MIC) {
    auto mc = M5.Mic.config();
    mc.magnification = gMicTune.mag;
    mc.over_sampling = gMicTune.os;
    M5.Mic.config(mc);
    uint32_t t0 = millis();
    if (M5.Mic.begin()) {
      use = USE_MIC;
      // the sound chip's gain (M5Unified has just set its own: analog 0 dB, digital +32 dB): register 0x14
      // keeps its input choice (0x10) with our analog gain, 0x17 is the digital volume
      bool a = M5.In_I2C.writeRegister8(0x18, 0x14, 0x10 | (gMicTune.pga > 10 ? 10 : gMicTune.pga), 400000);
      bool b = M5.In_I2C.writeRegister8(0x18, 0x17, gMicTune.vol, 400000);
      micRegsOk = a && b ? 1 : 0;
      micOnSince = millis();
    }
    micBeginMs = millis() - t0;
  }
  xSemaphoreGive(audioMutex);
}

// Low power (power.cpp): the sound chip is unused (no sound, tone or microphone, the speaker switched off).
bool audioIdle() { return use == USE_NONE && !toneOn && !sndOn && !micWanted; }


void audioLoop() {
  uint32_t now = millis();
  // the sleep timer ran out (the last 30 s already faded)
  if (sndOn && sndEndMs && (int32_t)(now - sndEndMs) >= 0) sndOn = false;
  if (toneOn && toneEndMs && (int32_t)(now - toneEndMs) >= 0) toneOn = false;

  Use want;
  if (toneOn) want = USE_SPEAKER;
  else if (micWanted) want = USE_MIC;
  else if (gNeedQuiet) want = USE_NONE;
  // Warm up silently during calibration or just before an optional Timer cue.
  else if (sndOn || liftPhase() == L_CALIBRATING || timerCueSoon()) want = USE_SPEAKER;
  else if (use == USE_SPEAKER && now - lastSoundMs < 3000) want = USE_SPEAKER;   // let the fade finish
  else want = USE_NONE;
  if (want != use) switchTo(want);
  else if (use == USE_SPEAKER && appliedGain != S.speakerGain) { switchTo(USE_NONE); switchTo(USE_SPEAKER); }

  // volume: the sound's 1..10, or the tone's (full for an alarm, per cue for Lift); capped on battery
  int v = toneOn ? toneVol : S.volume;
  if (onBattery() && v > sg::BATTERY_VOLUME_CAP) v = sg::BATTERY_VOLUME_CAP;
  uint8_t level = sg::speakerLevel(v);
  if (M5.Speaker.getVolume() != level) M5.Speaker.setVolume(level);
}
