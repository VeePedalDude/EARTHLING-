#!/usr/bin/env python3
"""End-to-end self test: the rig must catch the planted bugs in TremDelayBuggy,
pass TremDelayFixed, drive MIDI and encoders, and keep detectors honest."""
import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import numpy as np  # noqa: E402

from rig import analyze as A  # noqa: E402
from rig import build as B  # noqa: E402
from rig import controls as C  # noqa: E402
from rig import signals as S  # noqa: E402
from rig import suite as T  # noqa: E402

failures = []


def check(cond, msg):
    print(("  ok   " if cond else "  FAIL ") + msg)
    if not cond:
        failures.append(msg)


def main():
    tmp = Path(tempfile.mkdtemp(prefix="daisyrig-selftest-"))
    print("prototype generator")
    protos, _ = B.find_prototypes("int a;\nvoid f(int x) {}\nstatic inline float g(float y) { return y; }\n"
                                  "struct S { void m() {} };\nvoid h(int z = 3) {}\n")
    check(protos == ["void f(int x);", "static inline float g(float y);"], f"protos {protos}")

    print("control scripts")
    ev, _ = C.compile_script("board terrarium\nat 1 tap FS1 50ms\nramp 0 1 POT1 0 1", "seed", 2.0)
    fs = [e for e in ev if e[1] == 25]
    check(fs == [(1.0, 25, 0.0), (1.05, 25, 1.0)], "tap on active-low footswitch")
    check(len([e for e in ev if e[1] == 16]) == 1001, "1 ms ramp steps")

    print("click detector on clean and broken sines")
    sr = 48000
    t = np.arange(sr) / sr
    x = 0.25 * np.sin(2 * np.pi * 1000 * t)
    check(len(A.click_events(x, sr)) == 0, "clean sine: no clicks")
    y = x.copy()
    y[24000:] = 0.25 * np.sin(2 * np.pi * 1000 * t[24000:] + 1.0)
    check(len(A.click_events(y, sr)) == 1, "phase jump: one click")

    print("DaisySP-under-DaisyDuino hints")
    hint = B.explain("x.ino:2:10: fatal error: daisysp.h: No such file or directory\n"
                     "x.ino:3:1: error: 'OnePole' does not name a type")
    check("DaisyDuino.h" in hint and "fonepole" in hint, "daisysp.h include and OnePole explained")
    check("rename" in B.explain("x.ino:2:6: error: ‘daisysp::Tone tone’ redeclared as different kind of entity"),
          "Arduino name clash (tone) explained")

    print("scope (surgical-change check)")
    import subprocess
    src = ROOT / "examples/sketches/TremDelayFixed/TremDelayFixed.ino"
    ws = tmp / "ws.ino"
    ws.write_text(src.read_text().replace("\n  ", "\n    "))
    r = subprocess.run([sys.executable, str(ROOT / "daisyrig"), "scope", str(src), str(ws), "--strict"],
                       capture_output=True, text=True)
    check(r.returncode == 1 and '"whitespace_only_lines": 0' not in r.stdout, "reindent flagged as churn")

    print("TremDelayBuggy (must FAIL with the planted bugs)")
    rb = T.run_suite(ROOT / "examples/sketches/TremDelayBuggy", tmp / "buggy", board="terrarium",
                     ctls=["noon", "min", "footswitch"])
    msgs = " | ".join(f["msg"] for f in rb["findings"])
    check(any("out of bounds" in m for e in rb["sanitizers"] for m in e["errors"]), "UBSan catches index 48000")
    check("NaN" in msgs, "NaN/Inf at POT5 = 0")
    check("unwritten" not in msgs, "mono Terrarium: out[1] unwritten is not an error")
    ctl = tmp / "fs_raw.ctl"
    ctl.write_text("at 0.5 set D25 0\nat 0.56 set D25 1\n")   # raw FS1 tap on a stereo Seed
    rs = T.run_suite(ROOT / "examples/sketches/TremDelayBuggy", tmp / "buggy_seed", board="seed",
                     ctls=["noon"], ctl_files=[str(ctl)], asan=False)
    check("unwritten" in " | ".join(f["msg"] for f in rs["findings"]), "stereo Seed: out[1] unwritten in bypass")
    check("Serial output inside the audio callback" in msgs, "Serial in callback")
    noon_sine = next(r for r in rb["runs"] if r["ctl"] == "noon" and r["signal"] == "sine_1k")
    check(1.0 in noon_sine["metrics"]["click_times"], "click at buffer wrap (t = 1.000 s)")
    check(rb["memory"]["sram_bytes"] > 180_000, "188 KB buffer counted as internal SRAM")

    print("TremDelayFixed (must have no FAIL)")
    rf = T.run_suite(ROOT / "examples/sketches/TremDelayFixed", tmp / "fixed", board="terrarium",
                     ctls=["noon", "min", "sweep", "footswitch"], baseline=tmp / "buggy" / "results.json")
    fails = [f for f in rf["findings"] if f["severity"] == "FAIL"]
    check(not fails, f"no FAIL findings {fails}")
    check(rf["memory"]["sdram_bytes"] > 180_000 and rf["memory"]["sram_bytes"] < 10_000, "buffer moved to SDRAM")
    check(not rf["sanitizers"], "sanitizers clean")
    sweep_sine = next(r for r in rf["runs"] if r["ctl"] == "sweep" and r["signal"] == "sine_1k")
    check(sweep_sine["metrics"]["click_events"] == 0, "no zipper clicks while sweeping every pot")

    print("Terrarium template (TerrariumDuino.h, mono)")
    hdr = (ROOT / "terrarium/TerrariumDuino.h").read_text()
    check(hdr == (ROOT / "terrarium/TerrariumTemplate/TerrariumDuino.h").read_text(), "template header copy in sync")
    rt = T.run_suite(ROOT / "terrarium/TerrariumTemplate", tmp / "tmpl", board="terrarium",
                     ctls=["noon", "min", "max", "sweep", "footswitch", "toggles"])
    check(not [f for f in rt["findings"] if f["severity"] == "FAIL"], "template: no FAIL")
    fs = next(r for r in rt["runs"] if r["ctl"] == "footswitch" and r["signal"] == "sine_1k")
    check(fs["metrics"]["click_events"] == 0, "FS1 bypass crossfade: no clicks")
    check(rt["cpu"]["m7_estimate_pct"] < 20, f"CPU estimate sane with FTZ ({rt['cpu']['m7_estimate_pct']}%)")

    print("movement and tail measurements (rig/motion.py, synthetic audio)")
    from rig import motion as MO
    sr2 = 48000
    t = np.arange(int(MO.SINE_S * sr2)) / sr2
    pot = np.full_like(t, 0.5)                            # the knob script's pot position over time
    for (a, b), (v0, v1), label in MO.MOVES:
        m = (t >= a) & (t < b)
        if label.startswith("slow"):
            pot[m] = v0 + (v1 - v0) * (t[m] - a) / (b - a)
        else:
            pot[m] = v1
    for (a, b), (v0, v1), label in MO.MOVES:              # holds after each move
        nxt = [mv[0][0] for mv in MO.MOVES if mv[0][0] >= b]
        pot[(t >= b) & (t < (nxt[0] if nxt else MO.SINE_S))] = v1
    from scipy.signal import lfilter
    c = 1 - np.exp(-1 / (0.1 * sr2))                      # 100 ms knob glide, like a real sketch
    delay = lfilter([c], [1, c - 1], 100 + 1000 * pot, zi=[(100 + 500) * (1 - c)])[0]   # samples
    smooth = 0.25 * np.sin(2 * np.pi * MO.SINE_HZ * (t - delay / sr2))
    held = np.repeat(delay[::16], 16)[:len(t)]            # delay updated every 16 samples: stepped
    stepped = 0.25 * np.sin(2 * np.pi * MO.SINE_HZ * (t - np.round(held) / sr2))
    stills = {v: 0.25 * np.sin(2 * np.pi * MO.SINE_HZ * (t - (100 + 1000 * v) / sr2)) for v in MO.STILL_VALUES}
    js, jt = MO.knob_junk(smooth, sr2, stills), MO.knob_junk(stepped, sr2, stills)
    check(js["worst_moving_dbfs"] < -60, f"smooth delay glide is clean ({js['worst_moving_dbfs']} dBFS above 3 kHz)")
    check(jt["worst_moving_dbfs"] > -60 and jt["worst_rise_db"] > 15,
          f"stepped delay change is caught ({jt['worst_moving_dbfs']} dBFS, +{jt['worst_rise_db']} dB)")
    rng = np.random.default_rng(3)
    ir = np.zeros(8 * sr2)
    n = np.arange(8 * sr2 - sr2 // 10)
    ir[sr2 // 10:] = rng.standard_normal(len(n)) * 10 ** (-3 * n / (sr2 * 2.0))   # T60 = 2.0 s everywhere
    dec = MO.decay_times(ir, sr2)
    check(all(v and abs(v - 2.0) < 0.2 for v in dec.values()), f"decay per band of a 2.0 s tail: {dec}")
    flat = MO.wobble(0.25 * np.sin(2 * np.pi * 220 * t), sr2)
    dips = MO.wobble(0.25 * np.sin(2 * np.pi * 220 * t) * (1 - 0.8 * (np.sin(2 * np.pi * 0.5 * t) > 0.9)), sr2)
    check(flat["deep_dip_db"] > -0.5 and dips["deep_dip_db"] < -4,
          f"wobble: steady {flat['deep_dip_db']} dB, dipping {dips['deep_dip_db']} dB")

    print("EQ response (rig/eqresp.py, synthetic audio)")
    from rig import eqresp as EQ
    from scipy.signal import butter, lfilter as lf, sosfilt
    x = np.random.default_rng(1).standard_normal(int(EQ.NOISE_S * sr2)) * EQ.NOISE_RMS
    flat = EQ.response(x, x, sr2)
    check(all(abs(v) < 0.05 for v in flat.values()), "identity reads 0 dB in every band")
    w0 = 2 * np.pi * 120 / sr2                             # 2nd-order allpass at 120 Hz, Q 0.707
    al = np.sin(w0) / (2 * 0.70710678)
    ap = lf([1 - al, -2 * np.cos(w0), 1 + al], [1 + al, -2 * np.cos(w0), 1 - al], x)
    mixed = 0.5 * x + 0.5 * ap                             # the Void Choir bug: dry against a phase-turned copy
    h = EQ.holes(EQ.response(x, mixed, sr2))
    check(h and 80 <= min(float(k) for k, _, _ in h) <= 160, f"dry + allpassed copy: hole found at {[k for k, _, _ in h]}")
    dark = sosfilt(butter(2, 2000, "lp", fs=sr2, output="sos"), x)
    check(not EQ.holes(EQ.response(x, dark, sr2)), "treble roll-off is not a hole")
    found = []
    EQ.findings({"noon": EQ.response(x, mixed, sr2)}, lambda sev, m: found.append((sev, m)),
                {"noon": EQ.response(x, x, sr2)})
    check(any(sv == "WARN" and "new since" in m for sv, m in found) and any("EQ changed" in m for _, m in found),
          "new hole and changed bands flagged against a baseline")

    print("MIDI injection (DaisyDuino Pod/Midi example)")
    mid = ROOT / "third_party/DaisyDuino/examples/Pod/Midi"
    if mid.exists():
        b = B.build(mid, workdir=tmp / "midi")
        sdir, sigs = T.signal_dir(48000)
        ev, _ = C.compile_script("at 0.2 noteon 69 100\nat 0.8 noteoff 69", "pod", 2.0)
        evf = tmp / "midi.txt"
        C.write_events(ev, evf)
        r = T.run_one(b["bin"], sdir / "silence.wav", tmp / "midi.wav", evf)
        o, _ = S.read_wav(tmp / "midi.wav")
        seg = o[int(0.35 * sr):int(0.65 * sr), 0]
        spec = np.abs(np.fft.rfft(seg * np.hanning(len(seg)), 8 * len(seg)))
        f0 = np.argmax(spec[1:]) * sr / (8 * len(seg))
        check(r["rc"] == 0 and abs(f0 - 440) < 3, f"note 69 plays at {f0:.1f} Hz (expect 440)")
    print()
    print(f"{'PASS' if not failures else 'FAIL'}: {len(failures)} failure(s); artifacts in {tmp}")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
