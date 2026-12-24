// config.h: the numbers and addresses that may need changing, all in one place.
#pragma once
#include <stdint.h>
#include <stddef.h>

#include "build_flavor.h"
#if !WB_TESTER || WB_TESTER_DEBUG || WB_MIC_TRIAL || WB_BENCH
#error "Use the release builder in stick/install"
#endif
#define SERVER_WORD "the service"

#define PROGRAM_NAME "stick"          // reported to the collector as the board's program

// Screen, used upright.
const int SCREEN_W = 135;
const int SCREEN_H = 240;

// Buttons and the screen going dim and dark (milliseconds).
const uint32_t HOLD_MS = 700;           // a hold
const uint32_t RING_STOP_MS = 1500;     // holding this long stops a ringing alarm
const uint32_t DIM_MS = 20000, DARK_MS = 40000;                 // plugged in
const uint32_t DIM_MS_BATTERY = 10000, DARK_MS_BATTERY = 20000; // on battery
// (BACK_TO_CLOCK_MS, 60 s after the last press, was replaced 2026-12-06 by 15 minutes of dark: screen_idle.h)
const uint32_t SIDE_RUN_MS = 180;       // holding Side while setting a time: one step this often

// Shared audio driver defaults.
const uint32_t NOTE_RATE = 16000;
const uint8_t MIC_PGA = 0, MIC_ADC_VOL = 0xE7;
const uint8_t MIC_MAGNIFICATION = 16, MIC_OVERSAMPLING = 2;

// Preserve free space for system files and queued recordings.
const uint32_t LIFT_MAX_SECONDS = 180;
const size_t LIFT_KEEP_FREE = 768 * 1024;
const int LIFT_KEEP_NEWEST = 3;
const int LIFT_BEEP_VOLUME = 0;
const int CAL_BEEP_VOLUME = 6;

// Both tester builders set the origin in their temporary build_flavor.h.
#define SERVICE_URL WB_SERVICE_ORIGIN
#define WB_FOLDER "/wbt"
#define LIFT_DIR WB_FOLDER "/lift"
#define LIFTPROF_PATH WB_FOLDER "/liftprof.bin"
#define LIFTPROF_TMP WB_FOLDER "/liftprof.tmp"
#define BATLOG_PATH WB_FOLDER "/batlog.bin"
#define NVS_SETTINGS "wbt_set"
#define NVS_LIFT "wbt_lift"
#define NVS_PLAN "wbt_plan"
#define NVS_POWER "wbt_power"
#define NVS_PAIR "wbt_pair"        // the stick's id and key from pairing (tester_service.cpp)
#define NVS_NETS "wbt_nets"        // the Wi-Fi networks kept (tester_net.cpp)
#define NVS_UPDATE "wbt_upd"       // an update pulled and on trial (tester_service.cpp)
#define NVS_UPDNOTE "wbt_updn"     // "Updated to ..." once after the restart into a new program (update_screen.cpp)
// The file area is reached only through tester_fs.cpp's guard (fsx.h): any other use of LittleFS in this program
// does not build.
#define LittleFS LittleFS_is_reached_only_through_fsx_h_in_the_tester_build
