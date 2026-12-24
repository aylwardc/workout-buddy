// card_store.h: the Cards app's list (SPEC section 9): up to 12 cards, each a title and up to 240 letters
// of text, kept as one small JSON file. Plain C++ (no Arduino), tested on service by hosttest/test_cards.
#pragma once
#include <string>
#include <vector>
#include "json_mini.h"
#include "text_plain.h"

namespace cs {

const size_t MAX_CARDS = 12;
const size_t MAX_TEXT = 240;    // letters, not bytes (é is one letter)
const size_t MAX_TITLE = 32;

struct Card {
  std::string title, text;
};

// Titles compare loosely (case, spaces and punctuation ignored), so "Hotel" replaces "hotel".
inline std::string squash(const std::string &s) {
  std::string o;
  for (unsigned char c : s) if (isalnum(c) || c >= 0x80) o += (char)tolower(c);
  return o;
}

inline std::string trim(const std::string &s) {
  size_t a = s.find_first_not_of(" \t\r\n"), b = s.find_last_not_of(" \t\r\n");
  return a == std::string::npos ? std::string() : s.substr(a, b - a + 1);
}

enum Result { ADDED, REPLACED, FULL, NO_TITLE, NO_TEXT };
inline const char *resultWord(Result r) {
  static const char *const W[] = {"added", "replaced", "full: 12 cards already (delete one first)", "title is empty", "text is empty"};
  return W[r];
}

// Adds a card, or replaces the one with the same title (it keeps its place in the list). A longer text or
// title is cut to the limit (whole letters). `cut` tells whether anything was cut.
inline Result put(std::vector<Card> &cards, const std::string &title0, const std::string &text0, bool *cut = nullptr) {
  std::string title = trim(title0), text = trim(text0);
  if (squash(title).empty()) return NO_TITLE;
  if (text.empty()) return NO_TEXT;
  bool c = false;
  if (tp::letters(title) > MAX_TITLE) { title = tp::firstLetters(title, MAX_TITLE); c = true; }
  if (tp::letters(text) > MAX_TEXT) { text = tp::firstLetters(text, MAX_TEXT); c = true; }
  if (cut) *cut = c;
  for (auto &k : cards)
    if (squash(k.title) == squash(title)) { k.title = title; k.text = text; return REPLACED; }
  if (cards.size() >= MAX_CARDS) return FULL;
  cards.push_back({title, text});
  return ADDED;
}

inline bool remove(std::vector<Card> &cards, const std::string &title) {
  for (size_t i = 0; i < cards.size(); i++)
    if (squash(cards[i].title) == squash(title)) { cards.erase(cards.begin() + i); return true; }
  return false;
}

inline std::string toJson(const std::vector<Card> &cards) {
  std::string s = "[";
  for (size_t i = 0; i < cards.size(); i++)
    s += (i ? ",{\"title\":" : "{\"title\":") + js::quote(cards[i].title) + ",\"text\":" + js::quote(cards[i].text) + "}";
  return s + "]";
}

inline bool fromJson(const std::string &s, std::vector<Card> &out) {
  js::Value v;
  if (!js::parse(s, v) || v.type != js::Value::ARR) return false;
  out.clear();
  for (auto &e : v.arr) {
    if (out.size() >= MAX_CARDS) break;
    put(out, e.getStr("title"), e.getStr("text"));
  }
  return true;
}

}  // namespace cs
