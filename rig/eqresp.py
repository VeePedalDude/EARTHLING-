"""EQ response: what the effect does to each part of the spectrum, learned on the Void Choir.

White noise goes in (8 s, fixed seed). The gain against the input is measured in 1/3-octave bands
from 31.5 Hz to 16 kHz, averaged over the whole run, so a moving chorus or phaser shows its average
shape. The response is a power ratio (Welch), not a phase-locked transfer function, so it shows what the
ear hears from a moving effect rather than one frozen moment of it.

Two checks come out of it:
  holes:   a valley: bands more than HOLE_DB under the effect's own median level (40 Hz .. 10 kHz) with
           louder bands on both sides, so tone roll-offs don't count. This is how
           a split that turns the phase of the lows, then gets mixed back with the dry, shows up:
           the Void Choir lost 8 dB at 80-125 Hz at Mix noon this way.
  changes: against a baseline, any band that moved more than CHANGE_DB at the same setting.
"""
import math
from pathlib import Path

import numpy as np
from scipy import signal as sps

from . import signals as S

NOISE_S = 8.0
NOISE_RMS = 0.05                      # about -26 dBFS: plenty of headroom, above any gate
SKIP_S = 1.0                          # let gates, glides and buffers settle first
BANDS = [31.5, 40, 50, 63, 80, 100, 125, 160, 200, 250, 315, 400, 500, 630, 800, 1000, 1250, 1600,
         2000, 2500, 3150, 4000, 5000, 6300, 8000, 10000, 12500, 16000]
HOLE_DB = 4.0
HOLE_RANGE = (40.0, 10000.0)          # ends roll off on purpose in most pedals
CHANGE_DB = 3.0
SETTINGS = ("noon", "min", "max")     # control presets measured by `daisyrig test`


def make_noise(d, sr):
    d = Path(d)
    d.mkdir(parents=True, exist_ok=True)
    x = np.random.default_rng(1).standard_normal(int(NOISE_S * sr)) * NOISE_RMS
    S.write_wav(d / "eq_noise.wav", x, sr)
    return d / "eq_noise.wav"


def response(x_in, y_out, sr):
    """Gain of y over x per 1/3-octave band, in dB. Bands with no output read -120."""
    x = np.asarray(x_in, dtype=np.float64)
    y = np.asarray(y_out, dtype=np.float64)
    x = x[:, 0] if x.ndim > 1 else x
    y = y[:, 0] if y.ndim > 1 else y
    n = min(len(x), len(y))
    a = int(SKIP_S * sr)
    x, y = x[a:n], y[a:n]
    f, pxx = sps.welch(x, sr, nperseg=16384)
    _, pyy = sps.welch(y, sr, nperseg=16384)
    out = {}
    for fc in BANDS:
        if fc * 2 ** (1 / 6) > sr / 2:
            break
        m = (f >= fc / 2 ** (1 / 6)) & (f < fc * 2 ** (1 / 6))
        px, py = pxx[m].sum(), pyy[m].sum()
        out[_key(fc)] = round(float(10 * math.log10(py / px)) if py > 1e-30 and px > 0 else -120.0, 1)
    return out


def _key(fc):
    return f"{fc:g}"


def holes(resp):
    """Valleys: bands more than HOLE_DB under the effect's own median level AND under louder bands on
    both sides (within 2 octaves), so a plain treble roll-off or bass cut doesn't count.
    Returns [(band Hz, dB, dB under median)]."""
    inside = {k: v for k, v in resp.items() if HOLE_RANGE[0] <= float(k) <= HOLE_RANGE[1]}
    if len(inside) < 5:
        return []
    med = float(np.median(list(inside.values())))
    if med < -60:                       # effect is silent here (e.g. bypassed or muted): nothing to judge
        return []
    out = []
    for k, v in inside.items():
        f = float(k)
        left = [w for q, w in resp.items() if f / 4 <= float(q) < f]
        right = [w for q, w in resp.items() if f < float(q) <= f * 4]
        if v < med - HOLE_DB and left and right and min(max(left), max(right)) >= v + HOLE_DB:
            out.append((k, v, round(med - v, 1)))
    return out


def _span(rows):
    ks = [r[0] for r in rows]
    return ks[0] if len(ks) == 1 else f"{ks[0]}-{ks[-1]}"


def findings(eq, find, base=None):
    """eq = {setting: response}; base = the same block from a baseline results.json."""
    base = base or {}
    for setting, resp in eq.items():
        if not resp:
            continue
        h = holes(resp)
        b = base.get(setting)
        if h:
            worst = max(h, key=lambda r: r[2])
            new_hole = b is not None and not any(r[0] == worst[0] for r in holes(b))
            find("WARN" if new_hole else "INFO",
                 f"EQ hole at {setting}: {_span(h)} Hz, deepest {worst[0]} Hz at {worst[1]} dB "
                 f"({worst[2]} dB under the effect's own level)"
                 + (" - new since the baseline" if new_hole else "")
                 + ". Intended (phaser, notch)? If not: is the dry mixed against a phase-turned or "
                   "delayed copy of itself? Phase-match the dry")
        if b:
            moved = [(k, b[k], v) for k, v in resp.items() if k in b and abs(v - b[k]) > CHANGE_DB
                     and max(v, b[k]) > -60]
            if moved:
                k, a, c = max(moved, key=lambda r: abs(r[2] - r[1]))
                find("WARN", f"EQ changed at {setting}: {len(moved)} band(s) moved over {CHANGE_DB:g} dB, "
                             f"most at {k} Hz ({a} -> {c} dB). Intended? Listen there")


def table_md(eq, base=None):
    """Markdown table: one row per setting (and its baseline), one column per octave-ish band."""
    show = ["31.5", "63", "125", "250", "500", "1000", "2000", "4000", "8000", "16000"]
    L = ["| setting | " + " | ".join(show) + " | holes |", "|---|" + "---|" * (len(show) + 1)]
    for setting, resp in eq.items():
        if not resp:
            L.append(f"| {setting} | " + " | ".join("-" for _ in show) + " | no clean render (NaN/crash, see findings) |")
            continue
        rows = [(setting, resp)]
        if base and base.get(setting):
            rows.insert(0, (f"{setting} (before)", base[setting]))
        for name, r in rows:
            h = holes(r)
            L.append(f"| {name} | " + " | ".join(str(r.get(k, "-")) for k in show)
                     + f" | {_span(h) + ' Hz' if h else '-'} |")
    return L


def svg(curves, path, title="EQ response (gain vs input, 1/3 octave)"):
    """Write a small self-contained SVG line chart: curves = {label: response}."""
    W, H, l, r, t, b = 820, 420, 60, 190, 40, 50
    xs = [float(k) for k in BANDS]
    vals = [v for c in curves.values() for v in c.values() if v > -100]
    lo = math.floor((min(vals) if vals else -12) / 6) * 6 - 6
    hi = math.ceil((max(vals) if vals else 6) / 6) * 6 + 6
    X = lambda f: l + (math.log10(f) - math.log10(xs[0])) / (math.log10(xs[-1]) - math.log10(xs[0])) * (W - l - r)
    Y = lambda d: t + (hi - min(max(d, lo), hi)) / (hi - lo) * (H - t - b)
    colors = ["#2563eb", "#dc2626", "#16a34a", "#9333ea", "#ea580c", "#0891b2", "#4b5563", "#ca8a04"]
    o = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" font-family="sans-serif" font-size="12">',
         f'<rect width="{W}" height="{H}" fill="white"/>',
         f'<text x="{l}" y="22" font-size="14" font-weight="bold">{title}</text>']
    for d in range(int(lo), int(hi) + 1, 6):
        o.append(f'<line x1="{l}" x2="{W - r}" y1="{Y(d):.1f}" y2="{Y(d):.1f}" stroke="{"#999" if d == 0 else "#e5e7eb"}"/>')
        o.append(f'<text x="{l - 8}" y="{Y(d) + 4:.1f}" text-anchor="end">{d}</text>')
    for f in (31.5, 63, 125, 250, 500, 1000, 2000, 4000, 8000, 16000):
        o.append(f'<line x1="{X(f):.1f}" x2="{X(f):.1f}" y1="{t}" y2="{H - b}" stroke="#e5e7eb"/>')
        o.append(f'<text x="{X(f):.1f}" y="{H - b + 16}" text-anchor="middle">{f:g}</text>')
    o.append(f'<text x="{(l + W - r) / 2}" y="{H - 12}" text-anchor="middle">Hz</text>')
    o.append(f'<text x="16" y="{(t + H - b) / 2}" transform="rotate(-90 16 {(t + H - b) / 2})" text-anchor="middle">dB</text>')
    for i, (label, c) in enumerate(curves.items()):
        col = colors[i % len(colors)]
        pts = " ".join(f"{X(float(k)):.1f},{Y(v):.1f}" for k, v in c.items())
        dash = ' stroke-dasharray="6 4"' if "before" in label else ""
        o.append(f'<polyline fill="none" stroke="{col}" stroke-width="2"{dash} points="{pts}"/>')
        y = t + 14 + 18 * i
        o.append(f'<line x1="{W - r + 12}" x2="{W - r + 32}" y1="{y - 4}" y2="{y - 4}" stroke="{col}" stroke-width="3"{dash}/>')
        o.append(f'<text x="{W - r + 38}" y="{y}">{label}</text>')
    o.append("</svg>")
    Path(path).write_text("\n".join(o))
    return path
