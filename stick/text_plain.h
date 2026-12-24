// text_plain.h: makes any text drawable with the stick's fonts. The fonts (fonts_data.h) hold printable
// ASCII, the Latin-1 accented letters (é ñ ü ç ß à ö ...), curly quotes, dashes, the euro sign and "...".
// Every other letter is replaced by its plain form (ł -> l, Œ -> OE, Greek or Chinese -> ?), never
// dropped, so a word is always readable. Plain C++ (no Arduino), tested on service by hosttest/.
#pragma once
#include <stdint.h>
#include <string>

namespace tp {

// Does the font have this letter?
inline bool drawable(uint32_t c) {
  if (c >= 0x20 && c <= 0x7E) return true;
  if (c >= 0xA0 && c <= 0xFF) return true;
  switch (c) {
    case 0x2018: case 0x2019: case 0x201A: case 0x201C: case 0x201D: case 0x201E:
    case 0x2013: case 0x2014: case 0x2022: case 0x20AC: case 0x2026: return true;
  }
  return false;
}

// The plain form of a letter the font does not have.
inline std::string plainOf(uint32_t c) {
  // Latin Extended-A (0x100 to 0x17F), letter by letter
  static const char EXT_A[] =
      "AaAaAaCcCcCcCcDdDdEeEeEeEeEeGgGgGgGgHhHhIiIiIiIiIiJjJjKkkLlLlLlLlLlNnNnNnnNnOoOoOoOoRrRrRrSsSsSsSsTtTtTtUuUuUuUuUuUuWwYyYZzZzZzs";
  if (c == 0x152) return "OE";
  if (c == 0x153) return "oe";
  if (c == 0x132) return "IJ";
  if (c == 0x133) return "ij";
  if (c >= 0x100 && c <= 0x17F) return std::string(1, EXT_A[c - 0x100]);
  if (c == '\t') return " ";
  if (c == 0x2039) return "<";
  if (c == 0x203A) return ">";
  if (c >= 0x2010 && c <= 0x2015) return "-";
  if (c == 0x2032) return "'";
  if (c == 0x2033) return "\"";
  if (c >= 0x2000 && c <= 0x200A) return " ";   // the many widths of space
  if (c == 0x200B || c == 0xFEFF || c == 0x200D || c == 0x200C) return "";   // invisible joiners: nothing to show
  if (c == 0x2122) return "TM";
  if (c == 0x2116) return "No";
  if (c >= 0x0218 && c <= 0x021B) return std::string(1, "SsTt"[c - 0x218]);   // Romanian Ș ș Ț ț
  return "?";
}

// Decodes one UTF-8 letter at s[i]; returns it and moves i past it. A broken byte comes back as itself
// (as if it were Latin-1), so nothing is lost.
inline uint32_t nextLetter(const std::string &s, size_t &i, bool *broken = nullptr) {
  uint8_t b = (uint8_t)s[i];
  if (b < 0x80) { i++; return b; }
  int extra = (b & 0xE0) == 0xC0 ? 1 : (b & 0xF0) == 0xE0 ? 2 : (b & 0xF8) == 0xF0 ? 3 : -1;
  if (extra < 0 || i + extra >= s.size()) { i++; if (broken) *broken = true; return b; }   // a broken or cut-off letter
  uint32_t c = b & (0x3F >> extra);
  for (int k = 1; k <= extra; k++) {
    uint8_t n = (uint8_t)s[i + k];
    if ((n & 0xC0) != 0x80) { i++; if (broken) *broken = true; return b; }
    c = (c << 6) | (n & 0x3F);
  }
  i += extra + 1;
  return c;
}

inline void appendUtf8(std::string &o, uint32_t c) {
  if (c < 0x80) o += (char)c;
  else if (c < 0x800) { o += (char)(0xC0 | (c >> 6)); o += (char)(0x80 | (c & 0x3F)); }
  else if (c < 0x10000) { o += (char)(0xE0 | (c >> 12)); o += (char)(0x80 | ((c >> 6) & 0x3F)); o += (char)(0x80 | (c & 0x3F)); }
  else { o += (char)(0xF0 | (c >> 18)); o += (char)(0x80 | ((c >> 12) & 0x3F)); o += (char)(0x80 | ((c >> 6) & 0x3F)); o += (char)(0x80 | (c & 0x3F)); }
}

// True when every letter can be drawn as it is (the quick check before doing any work).
inline bool allDrawable(const std::string &s) {
  for (size_t i = 0; i < s.size();) {
    if ((uint8_t)s[i] < 0x80) { if (!drawable((uint8_t)s[i])) return false; i++; continue; }
    bool broken = false;
    if (!drawable(nextLetter(s, i, &broken)) || broken) return false;
  }
  return true;
}

// The text with every letter the font lacks replaced by its plain form (UTF-8 in, UTF-8 out).
inline std::string plain(const std::string &s) {
  if (allDrawable(s)) return s;
  std::string o;
  o.reserve(s.size());
  for (size_t i = 0; i < s.size();) {
    uint32_t c = nextLetter(s, i);
    if (drawable(c)) appendUtf8(o, c);
    else if (c == '\n') o += '\n';
    else o += plainOf(c);
  }
  return o;
}

// How many letters (not bytes) a UTF-8 text holds.
inline size_t letters(const std::string &s) {
  size_t n = 0;
  for (size_t i = 0; i < s.size();) { nextLetter(s, i); n++; }
  return n;
}

// The first `n` letters of a UTF-8 text (never cuts a letter in half).
inline std::string firstLetters(const std::string &s, size_t n) {
  size_t i = 0;
  for (size_t k = 0; k < n && i < s.size(); k++) nextLetter(s, i);
  return s.substr(0, i);
}

}  // namespace tp
