// Float32 inference for one unpadded sequence at 25 Hz. See export.py and infer.cpp.
#pragma once
#include <cmath>
#include <limits>
#include <math.h>
#include <stddef.h>
#include <stdint.h>
#include <string.h>
#include <vector>

namespace ln {

static const int C = 16, NB = 7, KIN = 7, KB = 5, NPH = 3;
static const int DIL[NB] = {1, 2, 4, 8, 16, 32, 64};
static const int HALO = (KIN / 2) + 2 * (1 + 2 + 4 + 8 + 16 + 32 + 64);   // 257 readings each way
static const float FS = 25.0f;
enum Kind { TWO = 2, FUSION = 3 };
static_assert(sizeof(float) == 4 && std::numeric_limits<float>::is_iec559);

struct Net {
  int kind = 0;
  std::vector<float> buf;
  Net() = default;
  Net(const Net &) = delete;
  Net &operator=(const Net &) = delete;
  uint32_t nf = 0;
  const float *extra = nullptr, *gate = nullptr;  // rich input projection and set-conditioned gains
  const float *inW = nullptr, *inB = nullptr, *bW[NB] = {}, *bB[NB] = {}, *hW = nullptr, *hB = nullptr, *pW = nullptr,
              *pB = nullptr;
};
inline uint32_t crc32(const uint8_t *p, size_t n) {   // zlib's CRC-32
  uint32_t c = 0xFFFFFFFFu;
  for (size_t i = 0; i < n; i++) {
    c ^= p[i];
    for (int k = 0; k < 8; k++) c = (c >> 1) ^ (0xEDB88320u & (0u - (c & 1u)));
  }
  return ~c;
}
inline uint32_t floatsFor(int kind) {
  const int base = C * 2 * KIN + C + NB * (C * C * KB + C) + C + 1 + NPH * (C + 1);
  return base + (kind == FUSION ? C * 9 * KIN + 12 * (11 + 1) + 11 * (12 + 1) : 0);
}

// LNT1 uses little-endian integers and IEEE binary32 values, followed by CRC-32.
inline bool load(const uint8_t *b, size_t len, Net &n) {
  n.buf.clear();
  const size_t H = 4 + 2 * 8 + 2 * NB + 4;
  if (len < H + 4 || memcmp(b, "LNT1", 4)) return false;
  auto u16 = [&](size_t o) { return (int)(b[o] | b[o + 1] << 8); };
  auto u32 = [&](size_t o) { return (uint32_t)b[o] | (uint32_t)b[o + 1] << 8 | (uint32_t)b[o + 2] << 16 | (uint32_t)b[o + 3] << 24; };
  int ver = u16(4), kind = u16(6);
  if (ver != 1 || (kind != TWO && kind != FUSION)) return false;
  if (u16(8) != C || u16(10) != NB || u16(12) != (kind == FUSION ? 11 : 2) || u16(14) != KIN || u16(16) != KB || u16(18) != NPH)
    return false;
  for (int j = 0; j < NB; j++) if (u16(20 + 2 * j) != DIL[j]) return false;
  uint32_t nf = u32(20 + 2 * NB);
  if (nf != floatsFor(kind) || len != H + 4 * (size_t)nf + 4) return false;
  if (crc32(b, H + 4 * (size_t)nf) != u32(H + 4 * (size_t)nf)) return false;
  n.buf.resize(nf);
  for (uint32_t i = 0; i < nf; ++i) {
    uint32_t bits = u32(H + 4 * i);
    memcpy(&n.buf[i], &bits, 4);
    if (!std::isfinite(n.buf[i])) { n.buf.clear(); return false; }
  }
  n.kind = kind;
  n.nf = nf;
  const float *p = n.buf.data();
  n.inW = p; p += C * 2 * KIN;
  n.inB = p; p += C;
  for (int j = 0; j < NB; j++) { n.bW[j] = p; p += C * C * KB; n.bB[j] = p; p += C; }
  n.hW = p; p += C;
  n.hB = p; p += 1;
  n.pW = p; p += NPH * C;
  n.pB = p; p += NPH;
  n.extra = kind == FUSION ? p : nullptr;
  n.gate = n.extra ? p + C * 9 * KIN : nullptr;
  return true;
}

// torch.nn.functional.softplus (beta 1, threshold 20)
inline float softplus(float x) { return x > 20.0f ? x : log1pf(expf(x)); }

// Features are already normalized, channel-major [channels][T]. Supply T density
// values and optionally 3*T logits in order neither, lifting, lowering.
inline bool forward(const Net &n, const float *features, int channels, int T,
                    float *dens, float *phase = nullptr) {
  if (n.buf.empty() || !features || !dens || channels != (n.extra ? 11 : 2) ||
      T <= 0 || T > std::numeric_limits<int>::max() / channels - 2 * HALO) return false;
  const float *rich = n.extra ? features : nullptr;
  float gain[11];
  if (rich) {
    // The gate sees the entire unpadded set, even for tiled convolution.
    const float *g = n.gate;
    float hidden[12];
    for (int j = 0; j < 12; ++j) hidden[j] = g[132+j];
    for (int c = 0; c < 11; ++c) {
      float sum = 0;
      for (int t = 0; t < T; ++t) { float v = rich[c*T+t]; sum += v*v; }
      float rms = sqrtf(sum/T);
      for (int j = 0; j < 12; ++j) hidden[j] += rms*g[j*11+c];
    }
    g += 144;
    for (int c = 0; c < 11; ++c) {
      float z = g[132+c];
      for (int j = 0; j < 12; ++j) if (hidden[j] > 0) z += hidden[j]*g[c*12+j];
      gain[c] = 2.f/(1.f + expf(-z));
    }
  }
  const int tile = 512;
  int rem[NB + 1];
  rem[NB] = 0;
  for (int j = NB - 1; j >= 0; j--) rem[j] = rem[j + 1] + 2 * DIL[j];
  const int W = tile + 2 * HALO;                 // the work arrays cover positions [o0 - HALO, o0 + tile + HALO)
  std::vector<float> input(channels * W), first(C * W), second(C * W);
  float *x = input.data(), *h0 = first.data(), *h1 = second.data();
  for (int o0 = 0; o0 < T; o0 += tile) {
    int o1 = o0 + tile < T ? o0 + tile : T;
    const int base = o0 - HALO;                  // position of index 0 of the work arrays
    // everything outside the set stays 0: that is torch's zero padding, at every layer
    memset(x, 0, 4 * (size_t)channels * W);
    memset(h0, 0, 4 * (size_t)C * W);
    memset(h1, 0, 4 * (size_t)C * W);
    {
      int lo = base < 0 ? 0 : base, hi = base + W > T ? T : base + W;
      for (int p = lo; p < hi; ++p)
        for (int c = 0; c < channels; ++c)
          x[(p-base)*channels+c] = features[c*T+p] * (rich ? gain[c] : 1.f);
    }
    auto range = [&](int r, int &lo, int &hi) { lo = o0 - r < 0 ? 0 : o0 - r; hi = o1 + r > T ? T : o1 + r; };
    // in: Conv1d(2, 16, 7, padding 3) and ReLU, into h0 (layout [position][channel])
    {
      int lo, hi;
      range(rem[0], lo, hi);
      for (int p = lo; p < hi; p++) {
        const float *xp = x + (size_t)(p - base - KIN / 2) * channels;
        float *o = h0 + (size_t)(p - base) * C;
        for (int oc = 0; oc < C; oc++) {
          const float *w = n.inW + (size_t)oc * 2 * KIN;
          float acc = n.inB[oc];
          for (int ic = 0; ic < 2; ic++)
            for (int k = 0; k < KIN; k++) acc += w[ic * KIN + k] * xp[(size_t)k * channels + ic];
          if (rich) {
            float z = 0;
            const float *ew = n.extra + oc * 9 * KIN;
            for (int ic = 0; ic < 9; ++ic)
              for (int k = 0; k < KIN; ++k) z += ew[ic*KIN+k]*xp[k*channels+ic+2];
            acc += z;
          }
          o[oc] = acc > 0 ? acc : 0;
        }
      }
    }
    float *hin = h0, *hout = h1;
    for (int j = 0; j < NB; j++) {
      int lo, hi, d = DIL[j];
      range(rem[j + 1], lo, hi);
      const float *Wj = n.bW[j], *Bj = n.bB[j];
      for (int p = lo; p < hi; p++) {
        const float *in0 = hin + (size_t)(p - base) * C;
        float *o = hout + (size_t)(p - base) * C;
        for (int oc = 0; oc < C; oc++) {
          const float *w = Wj + (size_t)oc * C * KB;
          float acc = Bj[oc];
          for (int k = 0; k < KB; k++) {
            const float *ip = in0 + (ptrdiff_t)(k - KB / 2) * d * C;
            for (int ic = 0; ic < C; ic++) acc += w[ic * KB + k] * ip[ic];
          }
          o[oc] = in0[oc] + (acc > 0 ? acc : 0);
        }
      }
      float *t = hin; hin = hout; hout = t;
    }
    // head (and phase) on the piece itself
    for (int p = o0; p < o1; p++) {
      const float *h = hin + (size_t)(p - base) * C;
      float acc = n.hB[0];
      for (int ic = 0; ic < C; ic++) acc += n.hW[ic] * h[ic];
      dens[p] = softplus(acc) / FS;
      if (phase)
        for (int c = 0; c < NPH; c++) {
          float q = n.pB[c];
          for (int ic = 0; ic < C; ic++) q += n.pW[c * C + ic] * h[ic];
          phase[(size_t)c * T + p] = q;
        }
    }
  }
  return true;
}

inline double sum(const float *dens, int T) {
  double s = 0;
  for (int p = 0; p < T; p++) s += dens[p];
  return s;
}

}  // namespace ln
