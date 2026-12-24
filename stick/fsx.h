// fsx.h: the file area as the Lift parts see it (lift.cpp, liftprof.cpp, power.cpp, storage.cpp).
//

// The testers' program (WB_TESTER): FSX is tester_fs.cpp's guard, which passes a call on to LittleFS only for a path

// recordings, the testers' program can never read, list, send or delete one of his. config.h makes any direct use of
// LittleFS fail to build in that program, so this guard is the only way in.
#pragma once
#include "config.h"
#include <FS.h>
struct TesterFs {
  bool begin();                                      // mounts the file area and makes WB_FOLDER (and LIFT_DIR)
  bool mounted();
  fs::File open(const char *path, const char *mode = "r");
  fs::File open(const String &path, const char *mode = "r") { return open(path.c_str(), mode); }
  bool exists(const char *path);
  bool exists(const String &path) { return exists(path.c_str()); }
  bool remove(const char *path);
  bool remove(const String &path) { return remove(path.c_str()); }
  bool rename(const char *from, const char *to);
  bool mkdir(const char *path);
  size_t totalBytes();
  size_t usedBytes();
  uint32_t refused();                                // calls refused since the start (GET /state, test flavour)
};
extern TesterFs TFS;
#define FSX TFS
