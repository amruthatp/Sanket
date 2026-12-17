"""Data: synthetic speech/noise generators + optional real audio folders.

Real data (optional): put .wav/.flac files in data/clean (speech) and data/noise.
If those folders are empty, fully synthetic speech-like signals and 7 synthetic noise
categories (engine, siren, machinery, blast, wind, alarm, babble) are used, so the whole
pipeline runs with no downloads.
"""
import math
import numpy as np
from scipy import signal

from .dsp import SR
from .paths import DATA

NOISE_TYPES = ["engine", "siren", "machinery", "blast", "wind", "alarm", "babble"]
TEST_SNRS = [-5, 0, 5, 10, 15]


def _rms(x):
    return float(np.sqrt(np.mean(np.square(x, dtype=np.float64)) + 1e-12))


def lp(x, fc):
    return signal.sosfilt(signal.butter(4, fc, "low", fs=SR, output="sos"), x)


def bp(x, lo, hi):
    return signal.sosfilt(signal.butter(4, [lo, hi], "band", fs=SR, output="sos"), x)


def _resonator(f, bw):
    r = np.exp(-np.pi * bw / SR)
    th = 2 * np.pi * f / SR
    return [1 - r], [1, -2 * r * np.cos(th), r * r]


VOWELS = [(730, 1090), (270, 2290), (300, 870), (530, 1840), (660, 1720)]


def synth_speech(n, rng):
    """Speech-like signal: pitched source, moving formants, syllabic on/off envelope."""
    k = int(n / SR * 3) + 3
    f0 = np.interp(np.arange(n), np.linspace(0, n, k), rng.uniform(90, 220, k))
    src = signal.sawtooth(2 * np.pi * np.cumsum(f0) / SR) + 0.02 * rng.standard_normal(n)
    nv = len(VOWELS)
    seg = int(0.15 * SR)
    ctrl = rng.dirichlet(np.ones(nv) * 0.3, size=n // seg + 2)
    xp = np.arange(len(ctrl)) * seg
    out = np.zeros(n)
    for v, (f1, f2) in enumerate(VOWELS):
        w = np.interp(np.arange(n), xp, ctrl[:, v])
        b, a = _resonator(f1 * rng.uniform(0.9, 1.1), 80)
        y = signal.lfilter(b, a, src)
        b, a = _resonator(f2 * rng.uniform(0.9, 1.1), 120)
        y = signal.lfilter(b, a, y)
        out += w * y
    env = np.zeros(n)
    pos = int(rng.uniform(0.0, 0.2) * SR)
    while pos < n:
        d = int(rng.uniform(0.08, 0.25) * SR)
        gap = int(rng.uniform(0.03, 0.3) * SR)
        env[pos:pos + d] = rng.uniform(0.5, 1.0)
        pos += d + gap
    hw = np.hanning(321)
    env = np.convolve(env, hw / hw.sum(), mode="same")
    out = out * env
    out = out / (np.max(np.abs(out)) + 1e-9)
    return (0.5 * out).astype(np.float32)


def synth_noise(kind, n, rng):
    t = np.arange(n) / SR
    if kind == "engine":
        f = rng.uniform(35, 70)
        x = sum((1.0 / h) * np.sin(2 * np.pi * f * h * t + rng.uniform(0, 6.28)) for h in range(1, 25))
        x = x + 0.3 * lp(rng.standard_normal(n), 800)
    elif kind == "siren":
        f = 900 + 400 * np.sin(2 * np.pi * rng.uniform(0.3, 0.8) * t)
        ph = 2 * np.pi * np.cumsum(f) / SR
        x = np.sin(ph) + 0.3 * np.sin(2 * ph) + 0.02 * rng.standard_normal(n)
    elif kind == "machinery":
        imp = np.zeros(n)
        period = SR / rng.uniform(5, 14)
        p = rng.uniform(0, period)
        while p < n:
            imp[int(p)] = rng.uniform(0.7, 1.3)
            p += period * rng.uniform(0.9, 1.1)
        b, a = _resonator(rng.uniform(1000, 3000), 300)
        x = signal.lfilter(b, a, imp) * 50 + 0.05 * lp(rng.standard_normal(n), 3000)
    elif kind == "blast":
        x = 0.02 * lp(rng.standard_normal(n), 300)
        p = rng.uniform(0.2, 1.0) * SR
        while p < n:
            ln = int(0.5 * SR)
            tau = rng.uniform(0.05, 0.2)
            burst = lp(rng.standard_normal(ln), 3000) * np.exp(-np.arange(ln) / SR / tau)
            e = min(n, int(p) + ln)
            x[int(p):e] += burst[:e - int(p)] * 3.0
            p += rng.uniform(0.8, 2.0) * SR
    elif kind == "wind":
        x = lp(rng.standard_normal(n), 600) * (1 + 0.5 * np.sin(2 * np.pi * 0.3 * t + rng.uniform(0, 6)))
    elif kind == "alarm":
        f = rng.choice([1000, 2000, 2800])
        gate = (np.sin(2 * np.pi * 2.0 * t) > 0).astype(float)
        gate = np.convolve(gate, np.hanning(161) / np.hanning(161).sum(), mode="same")
        x = gate * np.sin(2 * np.pi * f * t) + 0.01 * rng.standard_normal(n)
    elif kind == "babble":
        x = sum(synth_speech(n, rng) * rng.uniform(0.5, 1.0) for _ in range(4))
    else:
        raise ValueError(kind)
    x = np.asarray(x, np.float64)
    return (x / _rms(x)).astype(np.float32)


# ------------------------------------------------------------ optional real data
def _read_audio(path):
    try:
        import soundfile as sf
        x, sr = sf.read(str(path), dtype="float32", always_2d=False)
    except Exception:
        from scipy.io import wavfile
        sr, x = wavfile.read(str(path))
        x = x.astype(np.float32) / (32768.0 if x.dtype == np.int16 else 1.0)
    if x.ndim > 1:
        x = x.mean(axis=1)
    if sr != SR:
        g = math.gcd(int(sr), SR)
        x = signal.resample_poly(x, SR // g, int(sr) // g).astype(np.float32)
    return x


class _Bank:
    def __init__(self, sub, split):
        d = DATA / sub
        files = []
        if d.exists():
            files = sorted(p for p in d.rglob("*") if p.suffix.lower() in (".wav", ".flac"))
        n = len(files)
        # deterministic 80/10/10 split by file name (stable when files are added, mixes all sources)
        import hashlib
        def bucket(p):
            return int(hashlib.md5(p.name.encode()).hexdigest(), 16) % 10
        parts = {"train": [p for p in files if bucket(p) < 8],
                 "val": [p for p in files if bucket(p) == 8],
                 "test": [p for p in files if bucket(p) == 9]}
        self.files = parts[split] if n >= 10 else []

    def _crop(self, n, rng):
        for _ in range(5):
            try:
                x = _read_audio(self.files[int(rng.integers(len(self.files)))])
                break
            except Exception:
                x = None
        if x is None:
            return None
        if len(x) >= n:
            s = int(rng.integers(0, len(x) - n + 1))
            return x[s:s + n]
        out = np.zeros(n, np.float32)
        s = int(rng.integers(0, n - len(x) + 1))
        out[s:s + len(x)] = x
        return out


class SpeechBank(_Bank):
    def __init__(self, split="train"):
        super().__init__("clean", split)

    def clip(self, n, rng):
        x = self._crop(n, rng) if self.files else None
        if x is None:
            return synth_speech(n, rng)
        x = x / (np.max(np.abs(x)) + 1e-9) * 0.5 * rng.uniform(0.5, 1.0)
        # cheap MEMS-microphone coloration: random band limit / tilt (INMP441 + enclosure are not flat)
        r = rng.random()
        if r < 0.25:
            x = lp(x, rng.uniform(4500, 7500)).astype(np.float32)
        elif r < 0.45:
            x = (x - 0.6 * rng.uniform(0.3, 0.95) * np.concatenate([[0], x[:-1]])).astype(np.float32)
        return x


class NoiseBank(_Bank):
    def __init__(self, split="train"):
        super().__init__("noise", split)

    def clip(self, n, rng, kind=None):
        if kind is None:
            if self.files and rng.random() < 0.5:
                x = self._crop(n, rng)
                if x is not None:
                    return x / _rms(x)
            kind = NOISE_TYPES[int(rng.integers(len(NOISE_TYPES)))]
        return synth_noise(kind, n, rng)


def make_example(rng, n, speech, noise, kind=None, snr_db=None):
    clean = speech.clip(n, rng).astype(np.float64)
    nz = noise.clip(n, rng, kind).astype(np.float64)
    snr = float(rng.uniform(-5, 15) if snr_db is None else snr_db)
    nz = nz / _rms(nz) * _rms(clean) / (10 ** (snr / 20))
    noisy = clean + nz
    # laptop reference mic: noise through a short random path + 5 % speech leakage
    h = rng.standard_normal(8) * np.exp(-np.arange(8) / 3.0)
    h[0] = 1.0
    ref = signal.lfilter(h, [1.0], nz) + 0.05 * clean + 0.01 * _rms(nz) * rng.standard_normal(n)
    # contact mic: wearer voice (low-passed) + tiny self-noise + weak ambient pick-up
    contact = lp(clean, 1200) * rng.uniform(0.5, 1.0) + 0.004 * rng.standard_normal(n) + 0.05 * lp(nz, 400)
    peak = max(np.max(np.abs(noisy)), np.max(np.abs(clean)), np.max(np.abs(ref)), 1e-9)
    s = 0.95 / peak if peak > 0.95 else 1.0
    f32 = lambda a: (a * s).astype(np.float32)
    return dict(clean=f32(clean), noisy=f32(noisy), contact=f32(contact), ref=f32(ref),
                kind=kind or "mixed", snr=snr)


def make_test_set(n_per=3, dur=4.0, seed=2026):
    """Fixed test set: 7 noise categories x 5 SNRs x n_per utterances (synthetic, reproducible)."""
    sp = SpeechBank("test")
    nb = NoiseBank("test")
    n = int(dur * SR)
    out = []
    for ki, kind in enumerate(NOISE_TYPES):
        for si, snr in enumerate(TEST_SNRS):
            for i in range(n_per):
                rng = np.random.default_rng([seed, ki, si, i])
                out.append(make_example(rng, n, sp, nb, kind=kind, snr_db=snr))
    return out
