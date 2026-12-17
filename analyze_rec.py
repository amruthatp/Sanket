"""Measure the relay recordings:  python analyze_rec.py        (reads relay_rec\\node*_received_raw.wav and *_enhanced_nogate.wav)
Both files are on the same time line. Quiet frames of the raw recording = background, loud frames = speech.
Suppression = how much the background drops MORE than the speech drops. Also prints levels, peak and clipping.
Listen to relay_rec\\node*_enhanced_out.wav too: that is what the other node plays."""
import sys
from pathlib import Path
import numpy as np
from scipy.io import wavfile

def load(p):
    sr, x = wavfile.read(str(p))
    x = x.astype(np.float64) / (32768.0 if x.dtype == np.int16 else 1.0)
    return x.mean(1) if x.ndim > 1 else x

def frames(x, n=512):
    k = len(x) // n
    return np.sqrt(np.mean(x[:k * n].reshape(k, n) ** 2, axis=1) + 1e-12)

db = lambda v: 20 * np.log10(max(float(v), 1e-6))
folder = Path(sys.argv[1] if len(sys.argv) > 1 else "relay_rec")
for n in "AB":
    r, e, o = (folder / f"node{n}_{t}.wav" for t in ("received_raw", "enhanced_nogate", "enhanced_out"))
    if not (r.exists() and e.exists()):
        print(f"node {n}: no recording (node never sent audio to the relay, or run: python relay.py --record)")
        continue
    a, b = load(r), load(e)
    m = min(len(a), len(b)); a, b = a[:m], b[:m]
    fa, fb = frames(a), frames(b)
    k = min(len(fa), len(fb)); fa, fb = fa[:k], fb[:k]
    hi, lo = fa >= np.percentile(fa, 70), fa <= np.percentile(fa, 30)
    sp_a, sp_b = db(np.mean(fa[hi])), db(np.mean(fb[hi]))
    bg_a, bg_b = db(np.mean(fa[lo])), db(np.mean(fb[lo]))
    print(f"node {n}: {m / 16000:.0f} s   raw: rms {db(np.sqrt(np.mean(a ** 2))):.1f} dB, peak {np.max(np.abs(a)):.2f}, clipped samples {100 * np.mean(np.abs(a) > 0.97):.2f}%")
    print(f"        loud frames   raw {sp_a:.1f} dB -> enhanced {sp_b:.1f} dB  (speech change {sp_b - sp_a:+.1f} dB)")
    print(f"        quiet frames  raw {bg_a:.1f} dB -> enhanced {bg_b:.1f} dB  (background change {bg_b - bg_a:+.1f} dB)")
    gain = (sp_b - bg_b) - (sp_a - bg_a)
    print(f"        speech-to-background improvement {gain:+.1f} dB  ->", "WORKING" if gain > 6 else "WEAK (under 6 dB)")
    if o.exists():
        s = load(o)
        print(f"        sent to the other node: rms {db(np.sqrt(np.mean(s ** 2))):.1f} dB, peak {np.max(np.abs(s)):.2f}, forwarded {100 * np.mean(np.abs(s) > 1e-4):.0f}% of the time")
