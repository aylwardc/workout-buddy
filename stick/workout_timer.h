#pragma once
#include <stdint.h>

namespace workout_timer {

enum class Phase : uint8_t { Idle, Stopwatch, Work, Rest, Done };

class Timer {
 public:
  void reset() { *this = Timer{}; }

  void start(uint32_t now, uint32_t workSeconds, uint32_t restSeconds, uint16_t rounds) {
    reset();
    last_ = now;
    work_ = workSeconds;
    rest_ = restSeconds;
    rounds_ = rounds ? rounds : 1;
    phase_ = work_ ? Phase::Work : Phase::Stopwatch;
  }

  // Poll at least once per 32-bit clock wrap while running. Keep fractional
  // seconds across every pause and phase change, even if a poll skips rounds.
  void tick(uint32_t now) {
    if (!running()) return;
    elapsed_ += uint32_t(now - last_);
    last_ = now;
    if (!work_) return;

    const uint64_t seconds = elapsed_ / 1000;
    const uint64_t cycle = uint64_t(work_) + rest_;
    const uint64_t total = cycle * (rounds_ - 1) + work_;
    if (seconds >= total) {
      elapsed_ = total * 1000;
      round_ = rounds_;
      phase_ = Phase::Done;
      phaseSeconds_ = work_;
      return;
    }
    round_ = 1 + seconds / cycle;
    const uint64_t within = seconds % cycle;
    phase_ = within < work_ ? Phase::Work : Phase::Rest;
    phaseSeconds_ = within < work_ ? within : within - work_;
  }

  void pause(uint32_t now) {
    tick(now);
    if (running()) paused_ = true;
  }

  void resume(uint32_t now) {
    if (!paused_) return;
    last_ = now;
    paused_ = false;
  }

  bool running() const { return phase_ != Phase::Idle && !paused_ && !done(); }
  bool paused() const { return paused_; }
  bool done() const { return phase_ == Phase::Done; }
  Phase phase() const { return phase_; }
  uint16_t round() const { return round_; }
  uint64_t elapsedMs() const { return elapsed_; }

  // Whole-second phase lengths make duration minus elapsed floor the
  // remaining ceiling. Done holds the final work interval at its endpoint.
  uint32_t displaySeconds(bool remaining = true) const {
    if (phase_ == Phase::Stopwatch) return elapsed_ / 1000;
    if (!remaining) return phaseSeconds_;
    return (phase_ == Phase::Rest ? rest_ : work_) - phaseSeconds_;
  }

 private:
  uint64_t elapsed_ = 0;
  uint32_t last_ = 0, work_ = 0, rest_ = 0, phaseSeconds_ = 0;
  uint16_t round_ = 1, rounds_ = 1;
  Phase phase_ = Phase::Idle;
  bool paused_ = false;
};

}  // namespace workout_timer
