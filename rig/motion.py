"""Movement and tail checks, learned the hard way on CemeteryVerb.

1. knob_junk:  a steady 220 Hz sine goes in while one pot at a time moves (slow ramps and jumps).
               A clean effect makes little above 3 kHz from a 220 Hz sine, even when it bends pitch.
               Stepped delay changes, stair-stepped reads and zipper noise do. Each moving stretch is
               compared with the same stretch of time in renders where the pot sits still at the
               positions it moved between, so a setting that is simply brighter (more drive) doesn't
               count, and junk that keeps ringing in a long tail after a move is still caught.
2. decay:      a long impulse at noon; decay time per octave band from the Schroeder curve
               (T20, -5..-25 dB, scaled to 60 dB). Shows when a change darkens or shortens a tail.
3. wobble:     the same steady sine at noon and in every held-still render (each pot at 0 / 0.3 / 1 in
               turn, so one of them is usually the wet-only Mix setting); level in 20 ms windows with the
               slow trend removed. The deep-dip figure (1st percentile) is steady from run to run; when it
               drops by more than 2 dB against a baseline, the modulation is cancelling the signal more.
"""
from pathlib import Path

import numpy as np
from scipy import signal as sps

from . import signals as S
from .boards import BOARDS, SEED_ANALOG

SINE_HZ = 220.0
SINE_S = 10.0
IMPULSE_S = 20.0
JUNK_HZ = 3000.0
BANDS = [250, 500, 1000, 2000, 4000, 8000]

# the moving pot's script, and the still positions it is compared against
KNOB_SCRIPT = """board {board}
set ALLPOTS 0.5
ramp 1.5 2.5 {pot} 0.5 1.0
ramp 3.5 4.5 {pot} 1.0 0.0
at 5.5 set {pot} 1.0
at 7.0 set {pot} 0.3
"""
STILL_SCRIPT = "board {board}\nset ALLPOTS 0.5\nset {pot} {v}\n"
STILL_VALUES = (0.0, 0.3, 0.5, 1.0)
MOVES = [  # (window in s, pot positions it moves between, label)
    ((1.5, 2.5), (0.5, 1.0), "slow up"),
    ((3.5, 4.5), (1.0, 0.0), "slow down"),
    ((5.5, 6.0), (0.0, 1.0), "jump up"),
    ((7.0, 7.5), (1.0, 0.3), "jump down"),
]


def pot_names(board):
    """Pot pins of a board, by their friendly name where it has one."""
    b = BOARDS[board]
    rev = {v: k for k, v in b["names"].items()}
    rev_a = {v: k for k, v in SEED_ANALOG.items()}
    return [rev.get(p, rev_a.get(p, f"D{p}")) for p in b["pots"]]


def make_inputs(d, sr):
    """Steady sine (10 s, -12 dBFS) and a lone impulse with 20 s of room after it."""
    d = Path(d)
    d.mkdir(parents=True, exist_ok=True)
    t = np.arange(int(SINE_S * sr)) / sr
    S.write_wav(d / "motion_sine.wav", 0.25 * np.sin(2 * np.pi * SINE_HZ * t), sr)
    imp = np.zeros(int(IMPULSE_S * sr), np.float32)
    imp[int(0.1 * sr)] = 0.5
    S.write_wav(d / "motion_impulse.wav", imp, sr)
    return d / "motion_sine.wav", d / "motion_impulse.wav"


def knob_script(board, pot):
    return KNOB_SCRIPT.format(board=board, pot=pot)


def still_script(board, pot, v):
    return STILL_SCRIPT.format(board=board, pot=pot, v=v)


def _hf_db(x, sr, a, b):
    seg = x[int(a * sr):int(b * sr)]
    if len(seg) < 64:
        return -200.0
    sos = sps.butter(8, JUNK_HZ, "hp", fs=sr, output="sos")
    y = sps.sosfilt(sos, x[max(0, int(a * sr) - 4800):int(b * sr)])[-len(seg):]   # 0.1 s run-in for the filter
    return float(10 * np.log10(np.mean(y.astype(np.float64) ** 2) + 1e-20))


def knob_junk(out, sr, stills):
    """Per move: 3 kHz+ level while moving vs. the louder still render at its end positions, same window.
    stills: {pot value: render with the pot held there}."""
    x = np.asarray(out, dtype=np.float64)
    x = x[:, 0] if x.ndim > 1 else x
    rows = []
    for (ma, mb), ends, label in MOVES:
        moving = _hf_db(x, sr, ma, mb)
        still = max(_hf_db(np.asarray(stills[v], dtype=np.float64), sr, ma, mb) for v in ends)
        rows.append({"move": label, "moving_dbfs": round(moving, 1), "still_dbfs": round(still, 1),
                     "rise_db": round(moving - still, 1)})
    worst = max(rows, key=lambda r: r["moving_dbfs"])
    return {"moves": rows, "worst_moving_dbfs": worst["moving_dbfs"], "worst_move": worst["move"],
            "worst_rise_db": max(r["rise_db"] for r in rows)}


def decay_times(out, sr, start_s=0.1):
    """T60 (from T20) per octave band of an impulse response. None where the tail is too short."""
    x = np.asarray(out, dtype=np.float64)
    x = x[:, 0] if x.ndim > 1 else x
    x = x[int(start_s * sr):]
    if len(x) < sr or 10 * np.log10(np.mean(x[int(0.5 * sr):] ** 2) + 1e-30) < -100:
        return None                                           # nothing left after 0.5 s: not a time effect
    res = {}
    for fc in BANDS:
        hi = min(fc * 1.414, 0.45 * sr)
        sos = sps.butter(3, [fc / 1.414, hi], "bandpass", fs=sr, output="sos")
        y = sps.sosfilt(sos, x)
        e = np.cumsum((y ** 2)[::-1])[::-1]
        if e[0] <= 0:
            res[str(fc)] = None
            continue
        edc = 10 * np.log10(e / e[0] + 1e-30)
        i5, i25 = np.argmax(edc < -5), np.argmax(edc < -25)
        res[str(fc)] = round(float(3.0 * (i25 - i5) / sr), 2) if i25 > i5 else None
    return res


def wobble(out, sr, skip_s=3.0):
    """Level wobble of a steady sine, slow trend removed: peak-to-peak (1..99 %) and deep dip (1 %), in dB."""
    x = np.asarray(out, dtype=np.float64)
    x = x[:, 0] if x.ndim > 1 else x
    x = x[int(skip_s * sr):]
    w = int(0.02 * sr)
    n = len(x) // w
    if n < 120:
        return None
    r = 20 * np.log10(np.sqrt(np.mean(x[:n * w].reshape(n, w) ** 2, axis=1)) + 1e-9)
    k = 50                                                    # 1 s moving average = the slow trend
    d = (r - np.convolve(r, np.ones(k) / k, "same"))[k:-k]
    return {"wobble_pp_db": round(float(np.percentile(d, 99) - np.percentile(d, 1)), 2),
            "deep_dip_db": round(float(np.percentile(d, 1)), 2)}


def findings(m, find, base=None):
    """Turn motion results into findings. base = the same block from a baseline results.json."""
    for pot, kj in (m.get("knob_junk") or {}).items():
        if kj["worst_moving_dbfs"] > -60 and kj["worst_rise_db"] > 15:
            find("WARN", f"moving {pot} makes junk above 3 kHz on a 220 Hz sine: {kj['worst_moving_dbfs']} dBFS "
                         f"({kj['worst_move']}, +{kj['worst_rise_db']} dB over still). Stepped delay or "
                         f"parameter changes? Glide them per sample")
        if base:
            b = (base.get("knob_junk") or {}).get(pot)
            if b and kj["worst_moving_dbfs"] > b["worst_moving_dbfs"] + 6 and kj["worst_moving_dbfs"] > -80:
                find("WARN", f"moving {pot}: junk got worse, {b['worst_moving_dbfs']} -> {kj['worst_moving_dbfs']} dBFS")
    dec, bdec = m.get("decay"), (base or {}).get("decay")
    if dec and bdec:
        for fc, v in dec.items():
            o = bdec.get(fc)
            if v and o and abs(v - o) / o > 0.15:
                find("WARN", f"decay time at {fc} Hz changed {o} -> {v} s ({100 * (v - o) / o:+.0f}%)")
    wb, bwb = m.get("wobble") or {}, (base or {}).get("wobble") or {}
    worse = [(k, bwb[k]["deep_dip_db"], v["deep_dip_db"]) for k, v in wb.items()
             if v and isinstance(bwb.get(k), dict) and "deep_dip_db" in bwb[k]
             and v["deep_dip_db"] < bwb[k]["deep_dip_db"] - 2.0]
    if worse:
        k, a, b = min(worse, key=lambda w: w[2] - w[1])
        find("WARN", f"level dips on a steady note got deeper ({k}): {a} -> {b} dB"
                     + (f" (+{len(worse) - 1} more settings)" if len(worse) > 1 else "")
                     + ". Modulation cancelling the signal more (sample rate, interpolation or depth change?)")
