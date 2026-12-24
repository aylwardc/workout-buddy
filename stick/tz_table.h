// tz_table.h: time zone names people use (America/Los_Angeles) and the rule strings the C library
// understands ("PST8PDT,M3.2.0,M11.1.0" = Pacific, summer time from the 2nd Sunday of March to the 1st
// Sunday of November). The stick can't carry the whole world's time zone database, so it carries these;
// any other zone can still be set from the page by giving its rule string directly.
//

// exactly these, and tester_rules.h takes a phone browser's zone name to one of them. Checked against this computer's
// time zone database from November 2026 to the end of 2027 by hosttest/test_tester.cpp (every zone here, so both
// programs). (tzdata 2026f: British Columbia, Alberta and Manitoba stay on summer time from 1 November 2026: Vancouver
// UTC-7, Edmonton UTC-6 and Winnipeg UTC-5 all year. Vancouver was PST8PDT here until 2026-12-13.)
#pragma once
#include <string.h>

namespace tz {

struct Zone { const char *name; const char *rule; };

static const Zone ZONES[] = {
  {"America/Los_Angeles", "PST8PDT,M3.2.0,M11.1.0"},
  {"America/Vancouver", "MST7"},
  {"America/Denver", "MST7MDT,M3.2.0,M11.1.0"},
  {"America/Edmonton", "CST6"},
  {"America/Phoenix", "MST7"},
  {"America/Chicago", "CST6CDT,M3.2.0,M11.1.0"},
  {"America/Winnipeg", "EST5"},
  {"America/New_York", "EST5EDT,M3.2.0,M11.1.0"},
  {"America/Toronto", "EST5EDT,M3.2.0,M11.1.0"},
  {"America/Halifax", "AST4ADT,M3.2.0,M11.1.0"},
  {"America/Anchorage", "AKST9AKDT,M3.2.0,M11.1.0"},
  {"Pacific/Honolulu", "HST10"},
  {"America/Mexico_City", "CST6"},
  {"UTC", "UTC0"},
  {"Europe/London", "GMT0BST,M3.5.0/1,M10.5.0"},
  {"Europe/Dublin", "IST-1GMT0,M10.5.0,M3.5.0/1"},
  {"Europe/Lisbon", "WET0WEST,M3.5.0/1,M10.5.0"},
  {"Europe/Paris", "CET-1CEST,M3.5.0,M10.5.0/3"},
  {"Europe/Berlin", "CET-1CEST,M3.5.0,M10.5.0/3"},
  {"Europe/Madrid", "CET-1CEST,M3.5.0,M10.5.0/3"},
  {"Europe/Rome", "CET-1CEST,M3.5.0,M10.5.0/3"},
  {"Europe/Amsterdam", "CET-1CEST,M3.5.0,M10.5.0/3"},
  {"Europe/Athens", "EET-2EEST,M3.5.0/3,M10.5.0/4"},
  {"Asia/Kolkata", "IST-5:30"},
  {"Asia/Shanghai", "CST-8"},
  {"Asia/Tokyo", "JST-9"},
  {"Australia/Sydney", "AEST-10AEDT,M10.1.0,M4.1.0/3"},
  {"Pacific/Auckland", "NZST-12NZDT,M9.5.0,M4.1.0/3"},
};
const int ZONE_COUNT = sizeof(ZONES) / sizeof(ZONES[0]);
const char *const DEFAULT_ZONE = "UTC";

// The rule for a zone name, or the text itself when it already looks like a rule (has a digit and no
// slash), or nullptr when unknown.
inline const char *ruleFor(const char *name) {
  for (int i = 0; i < ZONE_COUNT; i++)
    if (!strcmp(ZONES[i].name, name)) return ZONES[i].rule;
  bool digit = false, slash = false;
  for (const char *p = name; *p; p++) { if (*p >= '0' && *p <= '9') digit = true; if (*p == '/') slash = true; }
  if (digit && !slash && strlen(name) < 60) return name;
  return nullptr;
}

}  // namespace tz
