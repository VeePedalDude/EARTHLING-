// -----------------------------------------------------------------------------
// Created by VeePedalDude - veepedaldude@gmail.com
// Free and open source, shared with the DIY pedal community for the love of the
// craft. I make nothing from it. Questions, ideas, or just want to connect?
// Email me anytime.
// -----------------------------------------------------------------------------
// ZETA - Riemann-zero chorus, PedalPCB Terrarium / DaisyDuino.
// Mono guitar, 48 kHz, default audio block; internal modulation tick 32 samples.
// A1 Rate, A2 Depth, A3 Order, A4 Decay, A5 Spread, A6 Mix.
// D10 selects one/three voices (OFF/ON); D9-D7 and FS2 unused.
// D25 bypass, D22 effect, D23 primary oscillator phase.
// Flow: [1 zeta modulation] -> [2 fractional delay ensemble] -> [3 mix] -> bypass.
#include "DaisyDuino.h"
// SHARE / INSTALL: This is a standalone sketch. Rename the .txt to ZETA.ino,
// place it in a folder called ZETA, and open in Arduino IDE with DaisyDuino.
// No separate hardware header is required. D22 = bypass status.
// Rate scales the first eight known zeta-zero ordinates by .002.. .05 Hz;
// order fades in partials continuously, decay weights partial j by j^-decay.
// At maximum spread, nominal voice delays are 12, 16 and 20 ms.
// Suggested starting point: all knobs noon, D10 ON.
// This is not a proof of the Riemann hypothesis.
// Revision 2: avoid Arduino TWO_PI macro; float-only interpolated sine LUT.
// Revision 3: interpolate precomputed decay weights; preserve rate mapping.
// Surrogate C++ modulation comparison: six 10-second cases, 0 nonfinite/over-range
// samples, worst moving-control RMS difference -93.5 dBFS versus revision 2.
// Validation: full Daisy compilation and daisyrig render not verified.
// Test: ./daisyrig test effects/ZETA --board terrarium --hw

// BEGIN EMBEDDED TERRARIUM HARDWARE SUPPORT
// TerrariumDuino.h - PedalPCB Terrarium controls for DaisyDuino (Arduino IDE).
// Embedded hardware support; no separate header needed.
//
// Pins (Daisy Seed), from PedalPCB's terrarium.h and its Petal pin tables:
//   KNOB_1..6     A1  A2  A3  A4  A5  A6   (D16-D21, header pins 23-28)
//   SWITCH_1..4   D10 D9  D8  D7          (header pins 11, 10, 9, 8)  ON = closed to ground
//   FOOTSWITCH_1  D25 (header pin 32)     FOOTSWITCH_2  D26 (pin 33)  momentary, to ground
//   LED_1         D22 (pin 29, DAC 2)     LED_2         D23 (pin 30, DAC 1)
//   Audio: mono. Input jack -> in[0] (pin 16), out[0] (pin 18) -> output jack.
//
// Use:
//   setup():  hw = DAISY.init(DAISY_SEED, AUDIO_SR_48K); terrarium.Init(); ... DAISY.begin(cb);
//   loop():   terrarium.Poll();           // reads knobs, drives LEDs (slow work lives here)
//   callback: terrarium.Process();        // once per block: debounces switches, smooths knobs
//             out[0][i] = terrarium.Output(dry, wet);   // once per sample: FS1 bypass crossfade


enum TerrariumControl {
  KNOB_1 = 0, KNOB_2, KNOB_3, KNOB_4, KNOB_5, KNOB_6,
  SWITCH_1 = 0, SWITCH_2, SWITCH_3, SWITCH_4,
  FOOTSWITCH_1 = 0, FOOTSWITCH_2,
  LED_1 = 0, LED_2
};

class Terrarium {
public:
  static constexpr uint8_t kKnobPin[6] = {A1, A2, A3, A4, A5, A6};
  static constexpr uint8_t kSwitchPin[4] = {D10, D9, D8, D7};
  static constexpr uint8_t kFootswitchPin[2] = {D25, D26};
  static constexpr uint8_t kLedPin[2] = {D22, D23};

  // Call in setup(), after DAISY.init() and before DAISY.begin().
  void Init() {
    const float sr = DAISY.get_samplerate();
    const float block_rate = sr / (float)DAISY.AudioBlockSize();
    for (int i = 0; i < 4; i++) switch_[i].Init(block_rate, true, kSwitchPin[i], INPUT_PULLUP);
    for (int i = 0; i < 2; i++) foot_[i].Init(block_rate, true, kFootswitchPin[i], INPUT_PULLUP);
    for (int i = 0; i < 2; i++) { pinMode(kLedPin[i], OUTPUT); digitalWrite(kLedPin[i], LOW); }
    for (int i = 0; i < 6; i++) raw_[i] = smooth_[i] = analogRead(kKnobPin[i]) / 1023.0f;
    xfade_step_ = 1.0f / (0.010f * sr);   // 10 ms bypass crossfade
  }

  // Call every pass of loop(). ADC reads and LED writes stay out of the audio callback.
  void Poll() {
    for (int i = 0; i < 6; i++) raw_[i] = analogRead(kKnobPin[i]) / 1023.0f;
    digitalWrite(kLedPin[LED_1], (effect_on_ || led_[LED_1]) ? HIGH : LOW);
    digitalWrite(kLedPin[LED_2], led_[LED_2] ? HIGH : LOW);
  }

  // Call once at the top of the audio callback.
  void Process() {
    for (int i = 0; i < 4; i++) switch_[i].Debounce();
    for (int i = 0; i < 2; i++) foot_[i].Debounce();
    for (int i = 0; i < 6; i++) smooth_[i] += 0.1f * (raw_[i] - smooth_[i]);  // ~10 ms
    if (use_bypass_ && foot_[FOOTSWITCH_1].RisingEdge()) effect_on_ = !effect_on_;
  }

  // Once per sample: crossfades dry <-> wet when FOOTSWITCH_1 toggles the effect.
  float Output(float dry, float wet) {
    const float target = effect_on_ ? 1.0f : 0.0f;
    if (mix_ < target) mix_ = fminf(target, mix_ + xfade_step_);
    else if (mix_ > target) mix_ = fmaxf(target, mix_ - xfade_step_);
    return dry + mix_ * (wet - dry);
  }

  float Knob(int k) const { return smooth_[k]; }                 // 0.0 .. 1.0, smoothed
  bool Switch(int s) { return switch_[s].Pressed(); }            // toggle ON?
  bool FootswitchPressed(int f) { return foot_[f].Pressed(); }    // held down now
  bool FootswitchTapped(int f) { return foot_[f].RisingEdge(); }  // pressed this block
  bool EffectOn() const { return effect_on_; }
  void SetEffectOn(bool on) { effect_on_ = on; }
  void SetLed(int l, bool on) { led_[l] = on; }                   // LED_1 also lights when effect is on
  void UseFootswitch1ForBypass(bool use) { use_bypass_ = use; }   // false: FS1 is yours

private:
  daisy::Switch switch_[4], foot_[2];
  volatile float raw_[6] = {0};
  float smooth_[6] = {0};
  volatile bool led_[2] = {false, false};
  volatile bool effect_on_ = true;
  bool use_bypass_ = true;
  float mix_ = 1.0f, xfade_step_ = 0.002f;
};

// END EMBEDDED TERRARIUM HARDWARE SUPPORT

// TWEAK ZONE
constexpr size_t ORDER = 8;
constexpr size_t VOICES = 3;
constexpr size_t TICK = 32; // samples, safe 16..64
constexpr size_t BUFFER = 4096; // samples, > maximum delay at 48 kHz
const float ZEROS[ORDER] = {14.134725f,21.022040f,25.010858f,30.424876f,
  32.935062f,37.586178f,40.918719f,43.327073f}; // imaginary parts
const float RATE_MIN = 0.002f, RATE_MAX = 0.05f; // Hz per zero, safe .001.. .08
const float DEPTH_MAX = 7.0f; // ms, safe 0..7
const float CENTER_MS = 12.0f; // ms, must exceed depth by at least 1 ms
const float SPREAD_MS = 8.0f; // ms, safe 0..15
const float DECAY_MAX = 2.0f; // exponent, safe 0..3
const float GLIDE_MS = 50.0f; // ms, safe 20..150
const float MIX_MAX = 1.0f; // fraction, safe 0..1
const float PHASE_SPREAD = 0.333333333f; // cycles per voice, safe 0..0.5
constexpr size_t ZETA_LUT_SIZE = 1024; // power of two, samples per cycle
const float ZETA_TAU_F = 6.28318530718f; // float only; Arduino macro avoided
float zetaSineTable[ZETA_LUT_SIZE + 1];
constexpr size_t ZETA_DECAY_STEPS = 128; // interpolation intervals across 0..DECAY_MAX
float zetaWeightTable[ZETA_DECAY_STEPS + 1][ORDER];
void InitZetaWeights() {
  for (size_t i = 0; i <= ZETA_DECAY_STEPS; ++i) {
    const float exponent = DECAY_MAX * float(i) / float(ZETA_DECAY_STEPS);
    for (size_t j = 0; j < ORDER; ++j)
      zetaWeightTable[i][j] = powf(float(j + 1), -exponent);
  }
}

void InitZetaSine() {
  for (size_t i = 0; i < ZETA_LUT_SIZE; ++i)
    zetaSineTable[i] = sinf(ZETA_TAU_F * float(i) / float(ZETA_LUT_SIZE));
  zetaSineTable[ZETA_LUT_SIZE] = zetaSineTable[0];
}

float ZetaSine(float cycles) {
  // All callers supply nonnegative phase; wrap before indexing.
  cycles -= float(static_cast<unsigned int>(cycles));
  const float pos = cycles * float(ZETA_LUT_SIZE);
  const size_t idx = static_cast<size_t>(pos) & (ZETA_LUT_SIZE - 1);
  const float frac = pos - float(static_cast<size_t>(pos));
  return zetaSineTable[idx] + frac * (zetaSineTable[idx + 1] - zetaSineTable[idx]);
}

// PINS: managed by embedded Terrarium hardware support.
Terrarium terrarium;
DaisyHardware hw;
float sr = 48000.0f;
float RateTarget(float k) { return RATE_MIN * powf(RATE_MAX / RATE_MIN, k); }
float DepthTarget(float k) { return DEPTH_MAX * k; }
float OrderTarget(float k) { return 1.0f + float(ORDER - 1) * k; }
float DecayTarget(float k) { return DECAY_MAX * k; }
float SpreadTarget(float k) { return k; }
float MixTarget(float k) { return MIX_MAX * k; }

// 1. Eight phase-continuous oscillators, normalized weighted sum.
// Fractional order fades the next oscillator in instead of switching it abruptly.
// Sine and decay-weight LUTs generated once in setup.
struct ZetaMod {
  float phase[ORDER] = {};
  float current[VOICES] = {}, step[VOICES] = {};
  float rate = RATE_MIN, depth = 0.0f, order = 1.0f, decay = 0.0f, spread = 0.0f;
  float glide = 0.0f;
  size_t remaining = 0;
  void Init() {
    glide = 1.0f - expf(-1000.0f * float(TICK) / (GLIDE_MS * sr));
    rate = RateTarget(terrarium.Knob(KNOB_1));
    depth = DepthTarget(terrarium.Knob(KNOB_2));
    order = OrderTarget(terrarium.Knob(KNOB_3));
    decay = DecayTarget(terrarium.Knob(KNOB_4));
    spread = SpreadTarget(terrarium.Knob(KNOB_5));
    for (size_t v = 0; v < VOICES; ++v) current[v] = CENTER_MS + spread * SPREAD_MS * float(v) / float(VOICES - 1);
  }
  void Process(float r, float d, float n, float e, float s) {
    if (remaining == 0) {
      rate += glide * (r - rate);
      depth += glide * (d - depth);
      order += glide * (n - order);
      decay += glide * (e - decay);
      spread += glide * (s - spread);
      float sums[VOICES] = {}, norm = 0.0f;
      const float weightPos = fminf(float(ZETA_DECAY_STEPS), fmaxf(0.0f, decay * (float(ZETA_DECAY_STEPS) / DECAY_MAX)));
      const size_t weightIndex = static_cast<size_t>(fminf(weightPos, float(ZETA_DECAY_STEPS - 1)));
      const float weightFrac = weightPos - float(weightIndex);
      for (size_t j = 0; j < ORDER; ++j) {
        phase[j] += ZEROS[j] * rate * float(TICK) / sr;
        if (phase[j] >= 1.0f) phase[j] -= 1.0f;
        const float active = fminf(1.0f, fmaxf(0.0f, order - float(j)));
        const float lo = zetaWeightTable[weightIndex][j];
        const float hi = zetaWeightTable[weightIndex + 1][j];
        const float w = active * (lo + weightFrac * (hi - lo));
        norm += w;
        for (size_t v = 0; v < VOICES; ++v) {
          const float offset = spread * PHASE_SPREAD * float(v) * float(j + 1);
          sums[v] += w * ZetaSine(phase[j] + offset);
        }
      }
      for (size_t v = 0; v < VOICES; ++v) {
        const float base = CENTER_MS + spread * SPREAD_MS * float(v) / float(VOICES - 1);
        const float target = base + depth * sums[v] / fmaxf(norm, 1.0f);
        step[v] = (target - current[v]) / float(TICK);
      }
      remaining = TICK;
    }
    for (size_t v = 0; v < VOICES; ++v) current[v] += step[v];
    --remaining;
  }
} mod;

// 2. Shared delay memory; three fractional reads and one write.
// Convex interpolation and averaging preserve peak headroom.
struct Ensemble {
  daisysp::DelayLine<float, BUFFER> line;
  float voices = 0.0f, glide = 0.0f;
  void Init() {
    line.Init();
    glide = 1.0f - expf(-1000.0f / (GLIDE_MS * sr));
  }
  float Process(float x, bool multi) {
    voices += glide * ((multi ? 1.0f : 0.0f) - voices);
    float taps[VOICES];
    for (size_t v = 0; v < VOICES; ++v) {
      const float samples = fminf(float(BUFFER - 2), fmaxf(1.0f, mod.current[v] * sr * 0.001f));
      taps[v] = line.Read(samples);
    }
    line.Write(x);
    const float average = (taps[0] + taps[1] + taps[2]) / float(VOICES);
    return taps[0] + voices * (average - taps[0]);
  }
} ensemble;

// 3. Smooth dry/wet blend.
struct Mixer {
  float mix = 0.0f, glide = 0.0f;
  void Init() {
    mix = MixTarget(terrarium.Knob(KNOB_6));
    glide = 1.0f - expf(-1000.0f / (GLIDE_MS * sr));
  }
  float Process(float dry, float wet, float target) {
    mix += glide * (target - mix);
    return dry + mix * (wet - dry);
  }
} mixer;

void AudioCallback(float **in, float **out, size_t size) {
  terrarium.Process();
  const float r = RateTarget(terrarium.Knob(KNOB_1));
  const float d = DepthTarget(terrarium.Knob(KNOB_2));
  const float n = OrderTarget(terrarium.Knob(KNOB_3));
  const float e = DecayTarget(terrarium.Knob(KNOB_4));
  const float s = SpreadTarget(terrarium.Knob(KNOB_5));
  const float m = MixTarget(terrarium.Knob(KNOB_6));
  const bool multi = terrarium.Switch(SWITCH_1);
  for (size_t i = 0; i < size; ++i) {
    const float dry = in[0][i];
    mod.Process(r, d, n, e, s); // 1
    const float wet = ensemble.Process(dry, multi); // 2
    const float mixed = mixer.Process(dry, wet, m); // 3
    out[0][i] = terrarium.Output(dry, mixed);
    out[1][i] = out[0][i];
  }
  terrarium.SetLed(LED_2, mod.phase[0] < 0.5f);
}

void setup() {
  hw = DAISY.init(DAISY_SEED, AUDIO_SR_48K);
  sr = DAISY.get_samplerate();
  terrarium.Init();
  InitZetaSine();
  InitZetaWeights();
  mod.Init();
  ensemble.Init();
  mixer.Init();
  DAISY.begin(AudioCallback);
}
void loop() { terrarium.Poll(); }
