// -----------------------------------------------------------------------------
// Created by VeePedalDude - veepedaldude@gmail.com
// Free and open source, shared with the DIY pedal community for the love of the
// craft. I make nothing from it. Questions, ideas, or just want to connect?
// Email me anytime.
// -----------------------------------------------------------------------------
// ClassicChorus - mono Terrarium / DaisyDuino, 48 kHz, default audio block.
// A1 Rate, A2 Depth, A3 Delay, A4 Mix, A5 Tone, A6 Level.
// D10: dual voice; D9-D7 and FS2 unused. D25 bypass, D22 active, D23 LFO.
// Flow: [1 modulated delay] -> [2 wet tone] -> [3 dry/wet and level] -> [4 bypass].
#include "DaisyDuino.h"
#include "TerrariumDuino.h"

// TWEAK ZONE
const float RATE_MIN = 0.1f, RATE_MAX = 5.0f; // Hz, safe 0.05..8
const float DEPTH_MAX = 5.0f; // ms, safe 0..5 with minimum delay below
const float DELAY_MIN = 8.0f, DELAY_MAX = 24.0f; // ms, safe 8..30
const float MIX_MAX = 0.85f; // fraction, safe 0..1
const float TONE_MIN = 800.0f, TONE_MAX = 12000.0f; // Hz, safe 500..16000
const float LEVEL_MIN = 0.0f, LEVEL_MAX = 1.0f; // linear, safe 0..1 (unity ceiling)
const float GLIDE_MS = 40.0f; // ms, safe 10..100
const float VOICE_GLIDE_MS = 25.0f; // ms, safe 10..100
const float SECOND_PHASE = 0.33333333f; // cycles, safe 0..1
const float SECOND_OFFSET_MS = 2.0f; // ms, safe 0..4
const size_t BUFFER_SIZE = 4096; // samples, must exceed max delay + depth + offset at 48k
const float TWO_PI = 6.28318530718f;

// PINS: supplied by TerrariumDuino.h
Terrarium terrarium;
DaisyHardware hw;
float sr = 48000.0f;
float CoefFromMs(float ms) { return 1.0f - expf(-1000.0f / (ms * sr)); }
float RateTarget(float k) { return RATE_MIN * powf(RATE_MAX / RATE_MIN, k); }
float DepthTarget(float k) { return DEPTH_MAX * k; }
float DelayTarget(float k) { return DELAY_MIN + (DELAY_MAX - DELAY_MIN) * k; }
float MixTarget(float k) { return MIX_MAX * k; }
float ToneTarget(float k) { return TONE_MIN * powf(TONE_MAX / TONE_MIN, k); }
float LevelTarget(float k) { return LEVEL_MIN + (LEVEL_MAX - LEVEL_MIN) * k; }

// 1. Fractional delay with bounded linear interpolation (convex, no overshoot).
struct ChorusDelay {
  daisysp::DelayLine<float, BUFFER_SIZE> line;
  float phase = 0.0f, rate = RATE_MIN, depth = 0.0f, center = DELAY_MIN;
  float voice = 0.0f, glide = 0.0f, voice_glide = 0.0f;
  void Init() {
    line.Init();
    glide = CoefFromMs(GLIDE_MS);
    voice_glide = CoefFromMs(VOICE_GLIDE_MS);
    rate = RateTarget(terrarium.Knob(KNOB_1));
    depth = DepthTarget(terrarium.Knob(KNOB_2));
    center = DelayTarget(terrarium.Knob(KNOB_3));
  }
  float Read(float ms) {
    const float samples = fmaxf(1.0f, fminf(float(BUFFER_SIZE - 2), ms * sr * 0.001f));
    return line.Read(samples);
  }
  float Process(float x, float r, float d, float c, bool dual) {
    rate += glide * (r - rate);
    depth += glide * (d - depth);
    center += glide * (c - center);
    voice += voice_glide * ((dual ? 1.0f : 0.0f) - voice);
    const float a = Read(center + depth * sinf(TWO_PI * phase));
    const float b = Read(center + SECOND_OFFSET_MS + depth * sinf(TWO_PI * (phase + SECOND_PHASE)));
    line.Write(x);
    phase += rate / sr;
    if (phase >= 1.0f) phase -= 1.0f;
    return a + 0.5f * voice * (b - a);
  }
} chorus;

// 2. Wet-only lowpass: coefficient smoothed at audio rate.
struct WetTone {
  float state = 0.0f, coef = 0.0f, glide = 0.0f;
  void Init() {
    glide = CoefFromMs(GLIDE_MS);
    coef = Target(ToneTarget(terrarium.Knob(KNOB_5)));
  }
  float Target(float hz) { return 1.0f - expf(-TWO_PI * hz / sr); }
  float Process(float x, float target) {
    coef += glide * (target - coef);
    state += coef * (x - state);
    return state;
  }
} wetTone;

// 3. Convex blend and output level: preserves headroom.
struct Blend {
  float mix = 0.0f, level = 1.0f, glide = 0.0f;
  void Init() {
    glide = CoefFromMs(GLIDE_MS);
    mix = MixTarget(terrarium.Knob(KNOB_4));
    level = LevelTarget(terrarium.Knob(KNOB_6));
  }
  float Process(float dry, float wet, float m, float l) {
    mix += glide * (m - mix);
    level += glide * (l - level);
    return level * (dry + mix * (wet - dry));
  }
} blend;

void AudioCallback(float **in, float **out, size_t size) {
  terrarium.Process();
  const float r = RateTarget(terrarium.Knob(KNOB_1));
  const float d = DepthTarget(terrarium.Knob(KNOB_2));
  const float c = DelayTarget(terrarium.Knob(KNOB_3));
  const float m = MixTarget(terrarium.Knob(KNOB_4));
  const float t = wetTone.Target(ToneTarget(terrarium.Knob(KNOB_5)));
  const float l = LevelTarget(terrarium.Knob(KNOB_6));
  const bool dual = terrarium.Switch(SWITCH_1);
  for (size_t i = 0; i < size; ++i) {
    const float dry = in[0][i];
    const float mod = chorus.Process(dry, r, d, c, dual); // 1
    const float wet = wetTone.Process(mod, t); // 2
    const float mixed = blend.Process(dry, wet, m, l); // 3
    out[0][i] = terrarium.Output(dry, mixed); // 4
    out[1][i] = out[0][i];
  }
  terrarium.SetLed(LED_2, chorus.phase < 0.5f);
}

void setup() {
  hw = DAISY.init(DAISY_SEED, AUDIO_SR_48K);
  sr = DAISY.get_samplerate();
  terrarium.Init();
  chorus.Init();
  wetTone.Init();
  blend.Init();
  DAISY.begin(AudioCallback);
}
void loop() { terrarium.Poll(); }
