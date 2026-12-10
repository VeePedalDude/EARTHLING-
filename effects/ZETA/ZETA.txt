// -----------------------------------------------------------------------------
// Created by VeePedalDude - veepedaldude@gmail.com
// Free and open source, shared with the DIY pedal community for the love of the
// craft. I make nothing from it. Questions, ideas, or just want to connect?
// Email me anytime.
// -----------------------------------------------------------------------------
// =============================================================================
// ZETA - Mathematical Modulation Engine
// PedalPCB Terrarium (Daisy Seed), Arduino IDE + DaisyDuino. 48 kHz, mono.
// Single file: the Terrarium hardware support is pasted in below, no extra
// headers to keep next to it.
//
// CONTROLS
//   A1 KNOB_1  Rate       speed of the whole engine (first zero 0.05..5 Hz)
//   A2 KNOB_2  Depth      how far every process is pushed
//   A3 KNOB_3  Order      how many zeta oscillators contribute (1..8, fades in)
//   A4 KNOB_4  Decay      how quickly higher zeros fade out (weight exponent 0..3)
//   A5 KNOB_5  Spread     phase separation between the four processes
//   A6 KNOB_6  Mix        dry/wet
//   D7  SWITCH_4  Chorus on/off       D8  SWITCH_3  Phaser on/off
//   D9  SWITCH_2  Tremolo on/off      D10 SWITCH_1  Resonant filter on/off
//   D25 FOOTSWITCH_1  bypass (10 ms crossfade)
//   D26 FOOTSWITCH_2  hold = rate ramps up; release = glides back to A1
//                     tap  = STEP mode on/off (zero-crossing clock, below)
//   D22 LED_1  effect on              D23 LED_2  follows the modulation
//
// SIGNAL FLOW
//   in -> [1 pre-conditioning] -> [1b zeta boost] -> [2 chorus] -> [3 phaser]
//      -> [4 filter] -> [5 tremolo] -> [6 post-conditioning] -> [7 mix]
//      -> bypass -> out
//   One ZETA engine drives stages 1b-5, each from its own phase position.
//   The boost's drive and level ride the tremolo's readout of the engine
//   (scaled by A2): crests arrive hotter and denser, troughs softer, so the
//   whole modulation reads deeper while the average level stays put.
//   Phaser: each all-pass stage k sits at its own zero ratio g_k / g_1 around
//   the sweep, so the notches fall at non-harmonic spacings.
//   STEP mode: every zero crossing of the engine is a clock tick. Each tick
//   moves the filter to the next zero's ratio (A3 sets how many zeros the
//   sequence cycles through) and flips the tremolo between full and dipped.
//   The crossings never repeat a pattern, so the rhythm is deterministic but
//   never loops.
//
// THE MATHS
//   The Riemann zeta function's nontrivial zeros sit at 1/2 + i*g, with
//   g = 14.134725, 21.022040, 25.010858, 30.424876, 32.935062, 37.586178,
//   40.918719, 43.327073 for the first eight. Oscillator j runs at
//       f_j = g_j * rate          (rate = A1 frequency / g_1)
//   so every oscillator keeps the exact frequency ratio of its zero to the
//   first one. The ratios are irrational, so the sum never repeats exactly:
//   deterministic, but never looping. Weights:
//       w_j = order_fade_j * (g_1 / g_j) ^ s,   s = A4 (0..3)
//   s = 1 is the 1/|rho| weighting the zeros carry in Riemann's explicit
//   formula for the primes; s = 0 is equal weight; s = 3 is nearly pure g_1.
//   The engine output is the normalized weighted sum
//       Z(t) = sum w_j sin(2 pi f_j t) / sum w_j,
//   with a partial loudness restore (DENSITY_COMP) so more zeros don't make
//   the modulation shallower, and a soft ceiling. One zero = a plain sine.
//   Process p reads the same Z delayed in time: Z(t + p * spread / f_1).
//   A time shift (not a per-oscillator phase offset) keeps the four
//   processes the same curve, so their mathematical relationship holds.
//   Phases are accumulators in cycles (0..1); knobs only change the step size,
//   so turning a knob never jumps the waveform.
//
// HOW TO TWEAK
//   Change values in the TWEAK ZONE only. Each says its unit and a safe range.
//   This is music, not a proof of the Riemann hypothesis.
//
// TEST (EARTHLING): ./daisyrig test effects/ZETA --board terrarium --hw
// =============================================================================
#include "DaisyDuino.h"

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

Terrarium terrarium;

// END EMBEDDED TERRARIUM HARDWARE SUPPORT

// =============================================================================
// TWEAK ZONE
// =============================================================================

// --- ZETA engine ---------------------------------------------------------------
const float RATE_MIN_HZ      = 0.05f;   // Hz, first zero at A1 = 0. Safe 0.01..0.5
const float RATE_MAX_HZ      = 5.0f;    // Hz, first zero at A1 = max. Safe 1..8
const float RATE_GLIDE_MS    = 150.0f;  // ms, how fast the rate follows A1. Safe 30..500
const float DECAY_EXP_MAX    = 3.0f;    // weight exponent at A4 = max. Safe 1..4
const float SPREAD_MAX       = 0.5f;    // cycles of zero 1 between processes at A5 = max. Safe 0..1
const float DENSITY_COMP     = 0.7f;    // 0 = plain average, 1 = full loudness restore. Safe 0..0.8
const float Z_CEILING        = 1.25f;   // soft ceiling of the engine (sine peak = 1). Safe 1.1..1.5
const int   ZETA_TICK        = 16;      // samples between engine updates (interpolated). Safe 8..48, divides 48

// --- FS2 ramp ------------------------------------------------------------------
const float RAMP_MULT        = 3.0f;    // rate x this while held. Safe 1.5..6
const float RAMP_CEIL_HZ     = 10.0f;   // Hz, ramp never pushes zero 1 above this. Safe 5..15
const float RAMP_UP_MS       = 1500.0f; // ms to reach full ramp. Safe 200..5000
const float RAMP_DOWN_MS     = 2500.0f; // ms to glide back. Safe 200..8000
const float TAP_MAX_MS       = 300.0f;  // ms, FS2 presses shorter than this toggle STEP. Safe 150..500

// --- STEP mode (zero-crossing clock) ------------------------------------------
const float STEP_HYSTERESIS  = 0.05f;   // engine units around zero, stops chatter. Safe 0.01..0.2
const float STEP_GLIDE_MS    = 8.0f;    // ms, filter glide between steps. Safe 2..50
const float STEP_GATE_MS     = 8.0f;    // ms, tremolo edge between full and dipped. Safe 1..20
const float STEP_MIN_MS      = 60.0f;   // ms, shortest gap between clock ticks (caps fast rates). Safe 30..200
const float STEP_FADE_MS     = 30.0f;   // ms, blend when STEP is switched. Safe 10..100

// --- 1 Pre-conditioning --------------------------------------------------------
const float INPUT_TRIM_DB    = 0.0f;    // dB into the effect. Safe -12..+6
const float DC_TRACK_HZ      = 5.0f;    // Hz, removes DC only (guitar lows untouched). Safe 2..15

// --- 1b Zeta boost (always on; set both dB to 0 for a clean front end) ------
const float BOOST_DB         = 6.0f;    // dB drive into the saturator at rest. Safe 0..18
const float BOOST_SWING_DB   = 6.0f;    // dB the drive swings with the engine at full A2. Safe 0..12
const float BOOST_LEVEL_FOLLOW = 1.0f;  // 0 = only the grit moves, 1 = the volume swings with it. Safe 0..1

// --- 2 Chorus (fractional delay) ----------------------------------------------
const float CHORUS_CENTER_MS = 10.0f;   // ms. Must exceed CHORUS_DEPTH_MS * Z_CEILING + 1. Safe 8..20
const float CHORUS_DEPTH_MS  = 5.0f;    // ms swing at full depth. Safe 0.5..5
const float CHORUS_MAX_CENTS = 25.0f;   // pitch wobble ceiling, any rate/order. Safe 5..60
const float CHORUS_WET       = 0.707f;  // level of dry and delayed copies. Safe 0.5..0.75

// --- 3 Phaser (6 all-pass stages) ----------------------------------------------
const int   PHASER_STAGES    = 6;       // all-pass stages, even. Safe 2..8
const float PHASER_LOW_HZ    = 150.0f;  // Hz, bottom of the sweep range. Safe 50..500
const float PHASER_HIGH_HZ   = 4000.0f; // Hz, top of the sweep range. Safe 1500..8000
const float PHASER_FEEDBACK  = 0.35f;   // resonance. Safe 0..0.6
const float PHASER_MAX_OCT_S = 80.0f;   // octaves/s sweep-speed ceiling (fast + complex). Safe 40..150
const float PHASER_LEVEL_DB  = 3.0f;    // dB, makes up what the notches remove. Safe 0..6
const float PHASER_ZETA_SPACING = 1.0f; // 0 = classic (all stages together), 1 = stages at zero ratios. Safe 0..1.5

// --- 4 Resonant filter (low-pass) ----------------------------------------------
const float FILTER_CENTER_HZ = 2200.0f; // Hz, cutoff with the engine at zero. Safe 800..4000
const float FILTER_OCTAVES   = 2.0f;    // octaves either side at full depth. Safe 0.5..2.5
const float FILTER_RES       = 0.3f;    // resonance 0..1. Safe 0..0.55
const float FILTER_LEVEL_DB  = -2.0f;   // dB, evens out the resonant bump. Safe -6..0
const float FILTER_MAX_OCT_S = 80.0f;   // octaves/s sweep-speed ceiling (fast + complex). Safe 40..150
const float FILTER_MIN_HZ    = 300.0f;  // Hz, hard floor. Safe 150..600
const float FILTER_MAX_HZ    = 12000.0f;// Hz, hard ceiling. Safe 6000..15000

// --- 5 Tremolo -----------------------------------------------------------------
const float TREM_DEPTH_MAX   = 0.9f;    // fraction of volume removed at full depth. Safe 0..1
const float TREM_MAKEUP      = 0.5f;    // 0 = none, 1 = average loudness fully restored. Safe 0..1

// --- 6 Post-conditioning ------------------------------------------------------
const float MAKEUP_DB        = 0.0f;    // dB on the wet path. Safe 0..6
const float LIMIT_KNEE       = 0.8f;    // output level where soft limiting starts. Safe 0.5..0.9
const float LIMIT_CEIL       = 0.95f;   // output never exceeds this. Safe 0.8..0.99

// --- Feel ----------------------------------------------------------------------
const float PARAM_GLIDE_MS   = 40.0f;   // ms, depth/order/decay/spread/mix smoothing. Safe 10..200
const float SWITCH_FADE_MS   = 25.0f;   // ms fade when a process is switched. Safe 5..100
const float DEPTH_CURVE      = 1.5f;    // A2 taper, >1 = finer at low depth. Safe 1..3

// =============================================================================
// PINS (PedalPCB Terrarium) - handled by the hardware support above
//   A1..A6 knobs, D10 D9 D8 D7 = SWITCH_1..4, D25/D26 footswitches,
//   D22/D23 LEDs. Process index below -> switch:
// =============================================================================
const int SW_CHORUS = SWITCH_4;   // D7
const int SW_PHASER = SWITCH_3;   // D8
const int SW_TREM   = SWITCH_2;   // D9
const int SW_FILTER = SWITCH_1;   // D10

// =============================================================================
// MODULES
// =============================================================================
float sample_rate = 48000.0f;
const float ZETA_TAU = 6.28318531f;          // not TWO_PI: that's an Arduino macro
float CoefFromMs(float ms, float rate) { return 1.0f / (ms * 0.001f * rate); }
float DbToGain(float db) { return powf(10.0f, db / 20.0f); }

// --- Lookup tables (built once in setup) -------------------------------------
const int ZETA_N        = 8;
const float ZETA_GAMMA[ZETA_N] = {14.134725f, 21.022040f, 25.010858f, 30.424876f,
                                  32.935062f, 37.586178f, 40.918719f, 43.327073f};
const int SINE_LUT_N    = 1024;   // points per cycle
const int WEIGHT_STEPS  = 64;     // decay-knob steps (interpolated)
const int ALLPASS_LUT_N = 256;    // phaser sweep steps (interpolated)
float sine_lut[SINE_LUT_N + 1];
float weight_lut[WEIGHT_STEPS + 1][ZETA_N];
float allpass_lut[ALLPASS_LUT_N + 1];

void InitTables() {
  for (int i = 0; i <= SINE_LUT_N; i++) sine_lut[i] = sinf(ZETA_TAU * (float)i / (float)SINE_LUT_N);
  for (int s = 0; s <= WEIGHT_STEPS; s++) {
    const float e = DECAY_EXP_MAX * (float)s / (float)WEIGHT_STEPS;
    for (int j = 0; j < ZETA_N; j++) weight_lut[s][j] = powf(ZETA_GAMMA[0] / ZETA_GAMMA[j], e);
  }
  // first-order all-pass coefficient across a log sweep PHASER_LOW..HIGH
  for (int i = 0; i <= ALLPASS_LUT_N; i++) {
    const float hz = PHASER_LOW_HZ * powf(PHASER_HIGH_HZ / PHASER_LOW_HZ, (float)i / (float)ALLPASS_LUT_N);
    const float t = tanf(PI_F * hz / sample_rate);
    allpass_lut[i] = (t - 1.0f) / (t + 1.0f);
  }
}

float LutRead(const float* lut, int n, float pos) {   // pos 0..1, linear interpolation
  pos = fclamp(pos, 0.0f, 1.0f) * (float)n;
  int i = (int)pos;
  if (i > n - 1) i = n - 1;
  const float f = pos - (float)i;
  return lut[i] + f * (lut[i + 1] - lut[i]);
}

float SineCycles(float ph) {                            // sin(2*pi*ph), ph in cycles
  ph -= floorf(ph);
  return LutRead(sine_lut, SINE_LUT_N, ph);
}

// --- ZETA engine: 8 zero-oscillators, four time-shifted readouts --------------
struct ZetaEngine {
  float phase[ZETA_N] = {0};
  float z[4] = {0}, z_prev[4] = {0};
  float slope_bound = 0.0f;   // max |dZ/dt| per second, for the sweep/pitch ceilings
  bool primed = false;

  static float SoftCeiling(float x) {    // identity to 1, then soft to Z_CEILING
    const float a = fabsf(x);
    if (a <= 1.0f) return x;
    const float room = Z_CEILING - 1.0f, t = (a - 1.0f) / room;
    const float y = 1.0f + room * t / (1.0f + t);
    return x < 0.0f ? -y : y;
  }

  // rate_hz = zero-1 frequency; order 1..8; decay 0..1; spread in cycles
  void Tick(float rate_hz, float order, float decay, float spread) {
    float w[ZETA_N];
    const float wpos = fclamp(decay, 0.0f, 1.0f) * (float)WEIGHT_STEPS;
    int wi = (int)wpos;
    if (wi > WEIGHT_STEPS - 1) wi = WEIGHT_STEPS - 1;
    const float wf = wpos - (float)wi;
    float l1 = 0.0f, l2 = 0.0f, lg = 0.0f;
    for (int j = 0; j < ZETA_N; j++) {
      const float fade = fclamp(order - (float)j, 0.0f, 1.0f);
      w[j] = fade * (weight_lut[wi][j] + wf * (weight_lut[wi + 1][j] - weight_lut[wi][j]));
      l1 += w[j];
      l2 += w[j] * w[j];
      lg += w[j] * ZETA_GAMMA[j];
    }
    const float norm = powf(l1 / sqrtf(l2), DENSITY_COMP) / l1;
    slope_bound = ZETA_TAU * rate_hz * (lg / ZETA_GAMMA[0]) * norm;
    for (int p = 0; p < 4; p++) {
      float sum = 0.0f;
      const float shift = (float)p * spread / ZETA_GAMMA[0];
      for (int j = 0; j < ZETA_N; j++) sum += w[j] * SineCycles(phase[j] + shift * ZETA_GAMMA[j]);
      z_prev[p] = z[p];
      z[p] = SoftCeiling(sum * norm);
      if (!primed) z_prev[p] = z[p];          // first tick: no ramp up from zero
    }
    primed = true;
    const float step = rate_hz / ZETA_GAMMA[0] * (float)ZETA_TICK / sample_rate;
    for (int j = 0; j < ZETA_N; j++) {
      phase[j] += step * ZETA_GAMMA[j];
      phase[j] -= floorf(phase[j]);
    }
  }
  // per-sample linear interpolation inside a tick; frac 0..1
  float Read(int p, float frac) const { return z_prev[p] + frac * (z[p] - z_prev[p]); }
};

// --- FS2: hold to ramp the rate ----------------------------------------------
struct RateRamp {
  float amount = 0.0f, up = 0.0f, down = 0.0f;
  void Init(float tick_rate) { up = 1.0f / (RAMP_UP_MS * 0.001f * tick_rate); down = 1.0f / (RAMP_DOWN_MS * 0.001f * tick_rate); }
  float Process(float rate_hz, bool held) {
    amount = held ? fminf(1.0f, amount + up) : fmaxf(0.0f, amount - down);
    const float s = amount * amount * (3.0f - 2.0f * amount);   // smoothstep
    const float target = fmaxf(rate_hz, fminf(rate_hz * RAMP_MULT, RAMP_CEIL_HZ));
    return rate_hz + s * (target - rate_hz);
  }
};

// --- Process on/off crossfade (shared by stages 2-5) -------------------------
struct Enable {
  float amt = 0.0f, coef = 0.001f;
  void Init() { coef = CoefFromMs(SWITCH_FADE_MS, sample_rate); }
  float Mix(float dry, float wet, bool on) { fonepole(amt, on ? 1.0f : 0.0f, coef); return dry + amt * (wet - dry); }
};

// 1 Pre-conditioning: slow DC tracker + input trim
struct PreCondition {
  float dc = 0.0f, coef = 0.0001f, trim = 1.0f;
  void Init() { coef = 2.0f * PI_F * DC_TRACK_HZ / sample_rate; trim = DbToGain(INPUT_TRIM_DB); }
  float Process(float x) { fonepole(dc, x, coef); return (x - dc) * trim; }
};

// 1b Zeta boost: drive into a smooth saturator, gain-matched back down.
//   drive_dB = BOOST_DB + BOOST_SWING_DB * depth * Z, set once per engine tick
//   and interpolated per sample. Small signals come out at unity (times the
//   level-follow swing); peaks are rounded more as the engine crests.
struct ZetaBoost {
  float g_prev = 1.0f, g = 1.0f, comp_prev = 1.0f, comp = 1.0f;
  float rest = 1.0f;
  bool primed = false;
  void Init() { rest = DbToGain(BOOST_DB); }
  void SetMod(float z, float depth) {            // once per engine tick
    const float gain = DbToGain(BOOST_DB + BOOST_SWING_DB * depth * z);
    g_prev = g;
    comp_prev = comp;
    g = gain;
    comp = powf(gain / rest, BOOST_LEVEL_FOLLOW) / gain;   // undo the drive, keep part of the swing
    if (!primed) { g_prev = g; comp_prev = comp; primed = true; }
  }
  static float Saturate(float x) {               // tanh-shaped, rational (no tanhf per sample)
    x = fclamp(x, -3.0f, 3.0f);
    const float x2 = x * x;
    return x * (27.0f + x2) / (27.0f + 9.0f * x2);
  }
  float Process(float x, float frac) const {
    const float gi = g_prev + frac * (g - g_prev);
    const float ci = comp_prev + frac * (comp - comp_prev);
    return Saturate(x * gi) * ci;
  }
};

// 2 Chorus: one fractional-delay voice against the dry, pitch wobble capped
const size_t CHORUS_BUF = 2048;   // 42 ms at 48 kHz
struct ZChorus {
  DelayLine<float, CHORUS_BUF> line;
  float depth_ms = 0.0f, coef = 0.001f, max_slope = 0.01f;
  Enable en;
  void Init() {
    line.Init();
    coef = CoefFromMs(PARAM_GLIDE_MS, sample_rate);
    max_slope = powf(2.0f, CHORUS_MAX_CENTS / 1200.0f) - 1.0f;   // pitch ratio deviation
    en.Init();
  }
  // depth 0..1, slope = engine |dZ/dt| bound (per second)
  float Process(float x, float z, float depth, float slope, bool on) {
    float target = CHORUS_DEPTH_MS * depth;
    const float pitch_cap_ms = 1000.0f * max_slope / fmaxf(slope, 1e-3f);
    if (target > pitch_cap_ms) target = pitch_cap_ms;
    fonepole(depth_ms, target, coef);
    line.Write(x);
    const float d = (CHORUS_CENTER_MS + depth_ms * z) * 0.001f * sample_rate;
    const float wet = CHORUS_WET * (x + line.ReadHermite(d));
    return en.Mix(x, wet, on);
  }
};

// 3 Phaser: first-order all-passes, coefficient from the interpolated table
//   (DaisySP's Phaser has its own LFO and can't follow an outside modulator)
struct Phaser6 {
  float s[PHASER_STAGES] = {0};
  float fb = 0.0f, level = 1.0f, oct_span = 1.0f;
  float offset[PHASER_STAGES] = {0};   // per-stage sweep offset (table units) from the zero ratios
  Enable en;
  void Init() {
    en.Init();
    level = DbToGain(PHASER_LEVEL_DB);
    oct_span = log2f(PHASER_HIGH_HZ / PHASER_LOW_HZ);
    float mean = 0.0f;
    for (int k = 0; k < PHASER_STAGES; k++) { offset[k] = log2f(ZETA_GAMMA[k] / ZETA_GAMMA[0]); mean += offset[k]; }
    mean /= (float)PHASER_STAGES;
    for (int k = 0; k < PHASER_STAGES; k++) offset[k] = PHASER_ZETA_SPACING * (offset[k] - mean) / oct_span;
  }
  // sweep depth after the speed ceiling; slope = engine |dZ/dt| bound (per second)
  float CapDepth(float depth, float slope) const {
    const float oct_per_s = 0.5f * depth * slope / Z_CEILING * oct_span;
    return oct_per_s > PHASER_MAX_OCT_S ? depth * PHASER_MAX_OCT_S / oct_per_s : depth;
  }
  float Process(float x, float z, float depth, bool on) {
    const float pos = 0.5f + 0.5f * depth * z / Z_CEILING;
    float y = x + PHASER_FEEDBACK * fb;
    for (int i = 0; i < PHASER_STAGES; i++) {   // y = a*x + s; s = x - a*y
      const float a = LutRead(allpass_lut, ALLPASS_LUT_N, pos + offset[i]);
      const float out = a * y + s[i];
      s[i] = y - a * out;
      y = out;
    }
    fb = SoftClip(y);
    return en.Mix(x, 0.5f * level * (x + y), on);
  }
};

// STEP mode: the engine's zero crossings as a clock (ticks at engine rate)
struct ZeroClock {
  float ratio_log[ZETA_N] = {0};   // log2(g_k / g_1)
  int index = 0, sign = 1;
  float filter_z = -1.0f, filter_target = -1.0f, gate = 1.0f, gate_s = 1.0f;
  float blend = 0.0f, glide = 0.1f, gate_coef = 0.01f, blend_coef = 0.01f;
  int since = 0, min_ticks = 1;   // engine ticks since the last clock tick
  void Init(float tick_rate) {
    for (int k = 0; k < ZETA_N; k++) ratio_log[k] = log2f(ZETA_GAMMA[k] / ZETA_GAMMA[0]);
    glide = CoefFromMs(STEP_GLIDE_MS, tick_rate);
    blend_coef = CoefFromMs(STEP_FADE_MS, tick_rate);
    gate_coef = CoefFromMs(STEP_GATE_MS, sample_rate);
    min_ticks = (int)(STEP_MIN_MS * 0.001f * tick_rate);
  }
  // once per engine tick: z = engine readout 0, order = A3 (1..8)
  void Tick(float z, float order, bool step_on) {
    if (since < min_ticks) since++;
    const bool crossed = (sign > 0 && z < -STEP_HYSTERESIS) || (sign < 0 && z > STEP_HYSTERESIS);
    if (crossed) sign = -sign;                   // always track the sign
    if (crossed && since >= min_ticks) {         // ...but tick no faster than STEP_MIN_MS
      since = 0;
      int count = (int)(order + 0.5f);
      if (count < 2) count = 2;
      index = (index + 1) % count;
      filter_target = 2.0f * ratio_log[index] / ratio_log[count - 1] - 1.0f;   // -1..+1 across the used zeros
      gate = -gate;
    }
    fonepole(filter_z, filter_target, glide);
    fonepole(blend, step_on ? 1.0f : 0.0f, blend_coef);
  }
  float Gate() { fonepole(gate_s, gate, gate_coef); return gate_s; }   // per sample
};

// 4 Resonant low-pass filter (DaisySP Svf), cutoff set once per engine tick
struct ResFilter {
  Svf svf;
  float level = 1.0f;
  Enable en;
  void Init() { svf.Init(sample_rate); svf.SetRes(FILTER_RES); svf.SetDrive(0.0f); svf.SetFreq(FILTER_CENTER_HZ); level = DbToGain(FILTER_LEVEL_DB); en.Init(); }
  // depth after the sweep-speed ceiling; slope = engine |dZ/dt| bound (per second)
  float CapDepth(float depth, float slope) const {
    const float oct_per_s = depth * FILTER_OCTAVES * slope;
    return oct_per_s > FILTER_MAX_OCT_S ? depth * FILTER_MAX_OCT_S / oct_per_s : depth;
  }
  void SetMod(float z, float depth) {
    const float hz = FILTER_CENTER_HZ * powf(2.0f, FILTER_OCTAVES * depth * z);
    svf.SetFreq(fclamp(hz, FILTER_MIN_HZ, FILTER_MAX_HZ));
  }
  float Process(float x, bool on) { svf.Process(x); return en.Mix(x, level * svf.Low(), on); }
};

// 5 Tremolo: gain dips below unity as the engine falls
struct ZTremolo {
  float d = 0.0f, makeup = 1.0f;
  Enable en;
  void Init() { en.Init(); }
  void SetDepth(float depth) {                 // once per engine tick
    d = TREM_DEPTH_MAX * depth;
    makeup = powf(1.0f - 0.5f * d, -0.5f * TREM_MAKEUP);
  }
  float Process(float x, float z, bool on) {
    const float g = fclamp(1.0f - d * (0.5f - 0.5f * z), 0.0f, 1.0f);
    return en.Mix(x, x * g * makeup, on);
  }
};

// 6 Post-conditioning: makeup gain + soft limiter
struct PostCondition {
  float makeup = 1.0f;
  void Init() { makeup = DbToGain(MAKEUP_DB); }
  float Process(float x) {
    x *= makeup;
    const float a = fabsf(x);
    if (a <= LIMIT_KNEE) return x;
    const float room = LIMIT_CEIL - LIMIT_KNEE, t = (a - LIMIT_KNEE) / room;
    const float y = LIMIT_KNEE + room * t / (1.0f + t);
    return x < 0.0f ? -y : y;
  }
};

// 7 Mix
struct DryWet {
  float mix = 0.5f, coef = 0.001f;
  void Init() { coef = CoefFromMs(PARAM_GLIDE_MS, sample_rate); }
  float Process(float dry, float wet, float target) { fonepole(mix, target, coef); return dry + mix * (wet - dry); }
};

ZetaEngine engine;
RateRamp ramp;
ZeroClock zclock;
PreCondition pre;
ZetaBoost boost;
ZChorus chorus;
Phaser6 phaser;
ResFilter filter_lp;
ZTremolo trem;
PostCondition post;
DryWet drywet;

// =============================================================================
// CONTROLS: knob -> parameter
// =============================================================================
float RateTarget(float k)   { return RATE_MIN_HZ * powf(RATE_MAX_HZ / RATE_MIN_HZ, k); }
float DepthTarget(float k)  { return powf(k, DEPTH_CURVE); }
float OrderTarget(float k)  { return 1.0f + 7.0f * k; }
float SpreadTarget(float k) { return SPREAD_MAX * k; }

// smoothed engine parameters (tick rate)
float rate_s = 0.5f, depth_s = 0.5f, order_s = 1.0f, decay_s = 0.0f, spread_s = 0.0f;
float phaser_depth = 0.5f;   // depth_s after the phaser speed ceiling
float rate_coef = 0.01f, param_coef = 0.01f;
int tick_pos = ZETA_TICK;   // forces an engine tick on the first sample
bool step_mode = false;     // FS2 tap toggles
float fs2_held_ms = 0.0f, block_ms = 1.0f;

// =============================================================================
// AUDIO (48-sample blocks; engine ticks every ZETA_TICK samples)
// =============================================================================
void AudioCallback(float** in, float** out, size_t size) {
  terrarium.Process();
  const bool on_ch = terrarium.Switch(SW_CHORUS), on_ph = terrarium.Switch(SW_PHASER);
  const bool on_tr = terrarium.Switch(SW_TREM),   on_fi = terrarium.Switch(SW_FILTER);
  const float mix_target = terrarium.Knob(KNOB_6);
  // FS2: tap toggles STEP, hold ramps the rate (only once it is clearly a hold)
  const bool fs2 = terrarium.FootswitchPressed(FOOTSWITCH_2);
  if (fs2) fs2_held_ms += block_ms;
  else {
    if (fs2_held_ms > 0.0f && fs2_held_ms < TAP_MAX_MS) step_mode = !step_mode;
    fs2_held_ms = 0.0f;
  }
  const bool ramp_on = fs2 && fs2_held_ms >= TAP_MAX_MS;

  for (size_t i = 0; i < size; i++) {
    if (tick_pos >= ZETA_TICK) {                     // engine update
      tick_pos = 0;
      fonepole(rate_s, RateTarget(terrarium.Knob(KNOB_1)), rate_coef);
      fonepole(depth_s, DepthTarget(terrarium.Knob(KNOB_2)), param_coef);
      fonepole(order_s, OrderTarget(terrarium.Knob(KNOB_3)), param_coef);
      fonepole(decay_s, terrarium.Knob(KNOB_4), param_coef);
      fonepole(spread_s, SpreadTarget(terrarium.Knob(KNOB_5)), param_coef);
      const float rate_hz = ramp.Process(rate_s, ramp_on);
      engine.Tick(rate_hz, order_s, decay_s, spread_s);
      zclock.Tick(engine.z[0], order_s, step_mode);
      const float filter_z = engine.z[3] + zclock.blend * (zclock.filter_z - engine.z[3]);
      phaser_depth = phaser.CapDepth(depth_s, engine.slope_bound);
      trem.SetDepth(depth_s);
      boost.SetMod(engine.z[2], depth_s);           // in step with the tremolo readout
      filter_lp.SetMod(filter_z, filter_lp.CapDepth(depth_s, engine.slope_bound));
      terrarium.SetLed(LED_2, terrarium.EffectOn() && engine.z[0] > 0.0f);
    }
    const float frac = (float)tick_pos / (float)ZETA_TICK;
    tick_pos++;

    const float dry = in[0][i];
    float x = pre.Process(dry);                                                   // 1
    x = boost.Process(x, frac);                                                   // 1b
    x = chorus.Process(x, engine.Read(0, frac), depth_s, engine.slope_bound, on_ch); // 2
    x = phaser.Process(x, engine.Read(1, frac), phaser_depth, on_ph);             // 3
    x = filter_lp.Process(x, on_fi);                                              // 4
    const float trem_z = engine.Read(2, frac);
    x = trem.Process(x, trem_z + zclock.blend * (zclock.Gate() - trem_z), on_tr);  // 5
    x = post.Process(x);                                                          // 6
    x = drywet.Process(dry, x, mix_target);                                       // 7
    out[0][i] = terrarium.Output(dry, x);                                         // bypass
    out[1][i] = out[0][i];
  }
}

// =============================================================================
// SETUP / LOOP
// =============================================================================
void setup() {
  DAISY.init(DAISY_SEED, AUDIO_SR_48K);
  sample_rate = DAISY.get_samplerate();
  const float tick_rate = sample_rate / (float)ZETA_TICK;
  terrarium.Init();

  InitTables();
  rate_coef = CoefFromMs(RATE_GLIDE_MS, tick_rate);
  param_coef = CoefFromMs(PARAM_GLIDE_MS, tick_rate);
  rate_s = RateTarget(terrarium.Knob(KNOB_1));
  depth_s = DepthTarget(terrarium.Knob(KNOB_2));
  order_s = OrderTarget(terrarium.Knob(KNOB_3));
  decay_s = terrarium.Knob(KNOB_4);
  spread_s = SpreadTarget(terrarium.Knob(KNOB_5));
  ramp.Init(tick_rate);
  zclock.Init(tick_rate);
  block_ms = 1000.0f * (float)DAISY.AudioBlockSize() / sample_rate;
  pre.Init();
  boost.Init();
  chorus.Init();
  phaser.Init();
  filter_lp.Init();
  trem.Init();
  post.Init();
  drywet.Init();

  DAISY.begin(AudioCallback);
}

void loop() {
  terrarium.Poll();
}
