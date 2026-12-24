// tester_fs.cpp: the testers' program's only way into the file area (fsx.h). Every call passes the folder rule
// (tester_rules.h tr::inFolder: WB_FOLDER itself or a path inside it) or is refused without touching the file area.


#include <LittleFS.h>   // before config.h, which (in the testers' program) makes the name LittleFS unusable elsewhere
#include "config.h"
#undef LittleFS         // this file only: the guard itself
static fs::LittleFSFS &realFs = LittleFS;
#include <Preferences.h>
#include "fsx.h"
#include "tester_rules.h"

TesterFs TFS;
static bool fsOk = false;
static volatile uint32_t nRefused = 0;

static bool ok(const char *path) {
  if (tr::inFolder(path, WB_FOLDER)) return true;
  nRefused++;
  return false;
}


// "stick", is not there): on his stick a file area that will not mount is left as it is (the program goes on without
// files) and never wiped.
bool TesterFs::begin() {
  fsOk = realFs.begin(false);
  if (!fsOk) {
    Preferences p;
    bool his = p.begin("stick", true);   // read-only: false when the namespace does not exist (nothing is read from it)
    if (his) p.end();
    if (!his) fsOk = realFs.begin(true);
  }
  if (fsOk) {
    realFs.mkdir(WB_FOLDER);
    realFs.mkdir(LIFT_DIR);
  }
  return fsOk;
}
bool TesterFs::mounted() { return fsOk; }
fs::File TesterFs::open(const char *path, const char *mode) {
  if (!fsOk || !ok(path)) return fs::File();
  return realFs.open(path, mode);
}
bool TesterFs::exists(const char *path) { return fsOk && ok(path) && realFs.exists(path); }
bool TesterFs::remove(const char *path) { return fsOk && ok(path) && realFs.remove(path); }
bool TesterFs::rename(const char *from, const char *to) { return fsOk && ok(from) && ok(to) && realFs.rename(from, to); }
bool TesterFs::mkdir(const char *path) { return fsOk && ok(path) && realFs.mkdir(path); }
size_t TesterFs::totalBytes() { return fsOk ? realFs.totalBytes() : 0; }
size_t TesterFs::usedBytes() { return fsOk ? realFs.usedBytes() : 0; }
uint32_t TesterFs::refused() { return nRefused; }

