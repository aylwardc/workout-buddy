// sound_gen.h: the sounds, made by arithmetic as they play (no sound files).
// Plain C++ with no Arduino parts, so the very same code is built on service by hosttest/ and
// checked there (levels, clipping, how bright or deep each sound is, the ocean's swells, the fades).
//
// Everything works on blocks of 16-bit samples at RATE samples a second, one channel. The caller says
// how loud (a gain from 0 to 1) at the start and at the end of each block; the gain slides smoothly
// in between so volume changes and fades never click.
#pragma once
#include <stdint.h>
#include <math.h>

namespace sg {

const int RATE = 22050;   
const float PI2 = 6.28318530718f;

enum Sound : uint8_t { WHITE, PINK, BROWN, FAN, OCEAN, RAIN, SOUND_COUNT };
static const char *const SOUND_NAMES[SOUND_COUNT] = {"White", "Pink", "Brown", "Fan", "Ocean", "Rain"};
static const char *const SOUND_KEYS[SOUND_COUNT] = {"white", "pink", "brown", "fan", "ocean", "rain"};

enum Tone : uint8_t { CHIME, BEEPS, RISE, TONE_COUNT,
  // short cues for the Lift app (not alarm tones: not in the alarm's list)
  CUE_COUNT_IN = 8,   // a tick at 0, 1 and 2 s, then one long beep at 3 s (0.45 s): "go"
  CUE_DOUBLE = 9,     // two short beeps: "stopped"
  CUE_POSE = 10 };    // one of the two beeps: a calibration pose was accepted
// How long to keep each cue on: its own length plus the second the speaker needs after being switched on
// (audio.cpp starts the cue's own clock only when its first sound reaches the speaker).
const uint32_t CUE_COUNT_IN_MS = 4800, CUE_DOUBLE_MS = 1800, CUE_POSE_MS = 1600;

// Only an accepted pose advances the counter. On the final one the fit and save
// have already run. A single beep still means "pick it up" if either failed.
template<class Play>
inline void calibrationCue(uint32_t &last, uint32_t ticks, bool saved, int volume, Play play) {
  if (ticks == last) return;
  last = ticks;
  if (volume > 0) play(saved ? CUE_DOUBLE : CUE_POSE, saved ? CUE_DOUBLE_MS : CUE_POSE_MS, volume);
}

static const char *const TONE_NAMES[TONE_COUNT] = {"Chime", "Beeps", "Rise"};
static const char *const TONE_KEYS[TONE_COUNT] = {"chime", "beeps", "rise"};

// A small, fast random number maker (xorshift). Same numbers on service and on the stick.
struct Rng {
  uint32_t s = 0x1234567u;
  inline uint32_t u32() { s ^= s << 13; s ^= s >> 17; s ^= s << 5; return s; }
  inline float uni() { return (int32_t)u32() * (1.0f / 2147483648.0f); }   // -1 .. 1
  inline float pos() { return (u32() >> 8) * (1.0f / 16777216.0f); }       // 0 .. 1
};

// Keeps loud moments under full scale without a hard edge (the samples never hit the limit).
inline float softLimit(float x) {
  const float k = 0.8f;   // below this nothing changes
  if (x > k) return k + (1 - k) * tanhf((x - k) / (1 - k));
  if (x < -k) return -k - (1 - k) * tanhf((-x - k) / (1 - k));
  return x;
}

inline int16_t toS16(float x) {
  x = softLimit(x);
  int v = (int)lrintf(x * 32767.0f);
  if (v > 32767) v = 32767;
  if (v < -32767) v = -32767;
  return (int16_t)v;
}

// Gain for the end of a sleep timer: full until the last 30 s, then a smooth fade to silence.
// msLeft < 0 means "no timer".
inline float timerGain(int64_t msLeft) {
  if (msLeft < 0) return 1.0f;
  if (msLeft >= 30000) return 1.0f;
  float x = msLeft / 30000.0f;   // 1 -> 0 over the last 30 s
  return x * x;                  // squared: sounds like an even fade to the ear
}

// The alarm starts quiet and reaches full volume after 30 s.
inline float alarmRamp(uint32_t msSinceStart) {
  float x = msSinceStart / 30000.0f;
  if (x > 1) x = 1;
  return 0.06f + 0.94f * x * x;
}

// A small two-pole filter (the standard "biquad"), used to cut the lows the tiny speaker can't play and to
// shape the rain.
struct Biquad {
  float b0 = 1, b1 = 0, b2 = 0, a1 = 0, a2 = 0, z1 = 0, z2 = 0;
  void set(int type, float hz, float q) {   // type 0 = low-pass, 1 = high-pass, 2 = band-pass
    float w = PI2 * hz / RATE, c = cosf(w), al = sinf(w) / (2 * q), a0 = 1 + al;
    if (type == 0) { b0 = (1 - c) / 2; b1 = 1 - c; b2 = b0; }
    else if (type == 1) { b0 = (1 + c) / 2; b1 = -(1 + c); b2 = b0; }
    else { b0 = al; b1 = 0; b2 = -al; }
    b0 /= a0; b1 /= a0; b2 /= a0; a1 = -2 * c / a0; a2 = (1 - al) / a0;
    z1 = z2 = 0;
  }
  inline float run(float x) {
    float y = b0 * x + z1;
    z1 = b1 * x - a1 * y + z2;
    z2 = b2 * x - a2 * y;
    return y;
  }
};

// A short "tick": a resonance struck by one impulse, dying away in a few milliseconds (a raindrop landing).
struct Tick {
  float y1 = 0, y2 = 0, k1 = 0, k2 = 0;
  inline void strike(float hz, float ms, float amp) {
    float r = expf(-1.0f / (RATE * ms * 0.001f));
    k1 = 2 * r * cosf(PI2 * hz / RATE);
    k2 = -r * r;
    y1 += amp;   // added, so a drop landing on the tail of another does not click
  }
  inline float run() {
    float y = k1 * y1 + k2 * y2;
    y2 = y1; y1 = y;
    return y;
  }
};

// The stick's speaker is tiny: below about 300 Hz it plays almost nothing, so that part of a sound only
// uses up loudness for no result. Every sound has it cut (SPEAKER_CUT_HZ) and is then set to the level
// below, chosen on service (hosttest/loudness.py) so all six sound about equally loud to the ear on a
// small speaker. Before 2026-11-30 the deep sounds were far quieter than White on the real stick.
const float SPEAKER_CUT_HZ = 300.0f;
static const float SOUND_GAIN[6] = {0.46f, 1.18f, 4.4f, 3.3f, 3.0f, 0.82f};   // White Pink Brown Fan Ocean Rain

// ------------------------------------------------------------------ noise sounds
struct NoiseGen {
  Sound kind = BROWN;
  Rng rng;
  float b0 = 0, b1 = 0, b2 = 0, b3 = 0, b4 = 0, b5 = 0, b6 = 0;   // pink filter
  float brown = 0;
  float lp1 = 0, lp2 = 0, lp3 = 0, hp = 0;                          // simple smoothing filters
  float humPhase = 0, wobble = 0;
  // ocean: one swell after another, each 8 to 12 s long
  float wavePos = 0, waveLen = 10, wavePeak = 1;
  // rain: a soft bed of hiss, a fine patter of tiny ticks, and heavier drops now and then
  Biquad rainBedHp, rainBedLp, patterBp, cut;
  Tick ticks[3];
  uint8_t nextTick = 0;
  float rainDrift = 1, rainDriftTo = 1;
  uint32_t n = 0;

  void reset(Sound k, uint32_t seed = 0x1234567u) {
    *this = NoiseGen();
    kind = k;
    rng.s = seed ? seed : 1;
    newWave();
    cut.set(1, SPEAKER_CUT_HZ, 0.707f);
    rainBedHp.set(1, 900.0f, 0.707f);
    rainBedLp.set(0, 6500.0f, 0.707f);
    patterBp.set(2, 3800.0f, 0.8f);
  }

  void newWave() {
    waveLen = 8.0f + 4.0f * rng.pos();     // 8 to 12 seconds
    wavePeak = 0.75f + 0.25f * rng.pos();
    wavePos = 0;
  }

  inline float pink(float w) {   // Paul Kellet's pink filter: -3 dB per octave
    b0 = 0.99886f * b0 + w * 0.0555179f;
    b1 = 0.99332f * b1 + w * 0.0750759f;
    b2 = 0.96900f * b2 + w * 0.1538520f;
    b3 = 0.86650f * b3 + w * 0.3104856f;
    b4 = 0.55000f * b4 + w * 0.5329522f;
    b5 = -0.7616f * b5 - w * 0.0168980f;
    float p = b0 + b1 + b2 + b3 + b4 + b5 + b6 + w * 0.5362f;
    b6 = w * 0.115926f;
    return p * 0.11f;
  }

  inline float brownStep(float w) {   // -6 dB per octave above about 15 Hz
    brown = 0.9957f * brown + 0.0425f * w;
    return brown;
  }

  inline float sample() {
    float w = rng.uni();
    switch (kind) {
      case WHITE:
        return w * 0.36f;
      case PINK:
        return pink(w) * 0.70f;
      case BROWN:
        return brownStep(w) * 0.62f;
      case FAN: {
        // deep rushing air (pink noise with the top taken off) plus a steady motor hum
        float p = pink(w);
        lp1 += 0.20f * (p - lp1);
        lp2 += 0.20f * (lp1 - lp2);
        wobble += 0.00002f * (rng.uni() - wobble * 0.01f);
        // the motor's note is 150 Hz; the tiny speaker plays only its overtones (300, 450, 600 Hz)
        humPhase += PI2 * 150.0f / RATE;
        if (humPhase > PI2) humPhase -= PI2;
        float hum = 0.5f * sinf(humPhase) + sinf(2 * humPhase) + 0.6f * sinf(3 * humPhase) + 0.3f * sinf(4 * humPhase);
        return lp2 * 1.0f + hum * 0.04f;
      }
      case OCEAN: {
        // a swell rises over about 40% of its length and falls back; the sound grows brighter at the top
        wavePos += 1.0f / RATE;
        if (wavePos >= waveLen) newWave();
        float x = wavePos / waveLen;
        float shape = x < 0.4f ? sinf(x / 0.4f * 1.5707963f) : cosf((x - 0.4f) / 0.6f * 1.5707963f);
        shape = shape * shape;
        float env = 0.10f + 0.90f * shape * wavePeak;
        float p = pink(w) * 0.65f + brownStep(w) * 0.55f;
        float c = 0.03f + 0.25f * env;   // brighter as it swells
        lp1 += c * (p - lp1);
        return lp1 * env * 1.0f;
      }
      case RAIN: {
        // Rain is three things at once:
        //  - a soft steady "shh" (noise with the lows and the very top taken off),
        //  - a fine patter: hundreds of tiny clicks a second at random strengths,
        //  - heavier drops a few times a second: short ticks, each at its own pitch, gone in milliseconds.
        // The whole thing drifts a little louder and softer over several seconds, as real rain does.
        float bed = rainBedLp.run(rainBedHp.run(w)) * 0.22f;
        float click = 0;
        if ((rng.u32() & 0x3f) == 0) {            // about 345 a second
          float a = rng.pos();
          click = (rng.u32() & 1 ? 1.0f : -1.0f) * a * a * a * 2.0f;   // most are faint, a few are sharp
        }
        float patter = patterBp.run(click);
        if (rng.u32() % 3200 == 0) {              // about 7 heavier drops a second
          float a = rng.pos();
          ticks[nextTick].strike(700.0f + 2600.0f * rng.pos(), 1.5f + 4.0f * rng.pos(), 0.03f + 0.12f * a * a);
          nextTick = (nextTick + 1) % 3;
        }
        float drops = ticks[0].run() + ticks[1].run() + ticks[2].run();
        if ((n & 0x3fff) == 0) rainDriftTo = 0.80f + 0.40f * rng.pos();   // a new strength every 0.74 s...
        rainDrift += 0.00003f * (rainDriftTo - rainDrift);                // ...reached slowly (about 1.5 s)
        n++;
        return (bed + patter + drops) * rainDrift;
      }
      default:
        return 0;
    }
  }

  // Fill `count` samples; gain slides from g0 to g1 across the block.
  void fill(int16_t *out, int count, float g0, float g1) {
    float g = g0, dg = (g1 - g0) / (count > 0 ? count : 1);
    const float level = SOUND_GAIN[kind];
    for (int i = 0; i < count; i++, g += dg) out[i] = toS16(cut.run(sample()) * level * g);
    if (kind != RAIN) n += count;   // rain counts its own samples
  }
};

// ------------------------------------------------------------------ alarm tones
struct ToneGen {
  Tone tone = CHIME;
  uint32_t t = 0;    // samples since the tone started
  float ph[4] = {0, 0, 0, 0};

  void reset(Tone k) { *this = ToneGen(); tone = k; }

  inline float osc(int i, float f) {
    ph[i] += PI2 * f / RATE;
    if (ph[i] > PI2) ph[i] -= PI2;
    return sinf(ph[i]);
  }

  inline float sample() {
    float s = 0;
    float sec = (float)t / RATE;
    switch (tone) {
      case CHIME: {
        // two bell strikes, high then low, every 2.4 s; each bell has three partials that die away
        float c = fmodf(sec, 2.4f);
        float e1 = c < 1.2f ? expf(-c * 3.0f) : 0;
        float c2 = c - 0.6f;
        float e2 = (c2 >= 0) ? expf(-c2 * 2.5f) : 0;
        float a = osc(0, 1046.5f) + 0.5f * osc(1, 1046.5f * 2.76f) * e1;
        float b = osc(2, 784.0f) + 0.5f * osc(3, 784.0f * 2.76f) * e2;
        float attack1 = c < 0.005f ? c / 0.005f : 1;
        float attack2 = (c2 >= 0 && c2 < 0.005f) ? c2 / 0.005f : 1;
        s = 0.45f * a * e1 * attack1 + 0.45f * b * e2 * attack2;
        break;
      }
      case BEEPS: {
        // four short beeps at 2 kHz, then a pause; 1.4 s per group
        float c = fmodf(sec, 1.4f);
        float on = 0;
        if (c < 0.8f) {
          float b = fmodf(c, 0.2f);
          if (b < 0.1f) {
            float edge = 0.004f;
            on = b < edge ? b / edge : (b > 0.1f - edge ? (0.1f - b) / edge : 1);
          }
        }
        float x = osc(0, 2000.0f);
        s = on * 0.7f * (x + 0.2f * osc(1, 6000.0f));
        break;
      }
      case RISE: {
        // a rising run of four notes, each 0.25 s, repeating every 1.25 s
        static const float notes[4] = {523.25f, 659.25f, 783.99f, 1046.5f};
        float c = fmodf(sec, 1.25f);
        int k = (int)(c / 0.25f);
        if (k < 4) {
          float in = c - k * 0.25f;
          float env = in < 0.01f ? in / 0.01f : (in > 0.22f ? (0.25f - in) / 0.03f : 1);
          if (env < 0) env = 0;
          float f = notes[k];
          s = env * 0.6f * (osc(0, f) + 0.3f * osc(1, 2 * f));
        } else {
          osc(0, 0); osc(1, 0);
        }
        break;
      }
      case CUE_COUNT_IN: {
        if (sec < 3.0f) {   // ticks: a 1.5 kHz knock dying away in about 40 ms
          float c = fmodf(sec, 1.0f);
          float env = c < 0.002f ? c / 0.002f : expf(-(c - 0.002f) * 80.0f);
          s = c < 0.08f ? 0.8f * env * osc(0, 1500.0f) : 0.0f;
        } else if (sec < 3.45f) {   // "go": 2 kHz, soft edges
          float c = sec - 3.0f, edge = 0.005f;
          float env = c < edge ? c / edge : (c > 0.45f - edge ? (0.45f - c) / edge : 1);
          s = 0.75f * env * (osc(0, 2000.0f) + 0.2f * osc(1, 4000.0f));
        }
        break;
      }
      case CUE_POSE:
      case CUE_DOUBLE: {   // two 0.15 s beeps at 2 kHz, 0.12 s apart
        float c = sec < 0.27f ? sec : sec - 0.27f, edge = 0.005f;
        if (sec < (tone == CUE_POSE ? 0.15f : 0.42f) && c < 0.15f) {
          float env = c < edge ? c / edge : (c > 0.15f - edge ? (0.15f - c) / edge : 1);
          s = 0.75f * env * (osc(0, 2000.0f) + 0.2f * osc(1, 4000.0f));
        }
        break;
      }
      default:
        break;
    }
    t++;
    return s;
  }

  void fill(int16_t *out, int count, float g0, float g1) {
    float g = g0, dg = (g1 - g0) / (count > 0 ? count : 1);
    for (int i = 0; i < count; i++, g += dg) out[i] = toS16(sample() * g);
  }
};

// Volume 1..10 to the speaker's own volume setting (0..255; M5Unified squares it, so these steps
// sound fairly even). On battery the top is capped at step 7, under the 75% M5Stack recommends.
inline uint8_t speakerLevel(int volume) {
  static const uint8_t table[11] = {0, 70, 92, 112, 130, 146, 162, 178, 200, 225, 250};
  if (volume < 0) volume = 0;
  if (volume > 10) volume = 10;
  return table[volume];
}
const int BATTERY_VOLUME_CAP = 7;

}  // namespace sg
