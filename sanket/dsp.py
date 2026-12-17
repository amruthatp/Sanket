"""Core DSP: STFT/iSTFT, metrics, classical baselines, log-mel features.

Framing (must match the torch version in tdsp.py):
  16 kHz, 512-sample (32 ms) sqrt-Hann window, 256-sample (16 ms) hop, 257 bins.
  The signal is padded with HOP zeros in front and zeros at the end so that every
  sample is covered by two frames.
"""
import numpy as np
from numpy.lib.stride_tricks import sliding_window_view
from scipy import signal
from scipy.ndimage import minimum_filter1d

SR = 16000
NFFT = 512
HOP = 256
NBINS = NFFT // 2 + 1
HIDDEN = 128      # GRU width of the enhancement network
LAYERS = 2        # GRU layers
WIN = np.sqrt(np.hanning(NFFT + 1)[:-1]).astype(np.float32)  # periodic sqrt-Hann


def n_frames(n):
    return int(np.ceil(n / HOP)) + 1


def stft(x):
    x = np.asarray(x, dtype=np.float32)
    nfr = n_frames(len(x))
    p = np.zeros((nfr + 1) * HOP, dtype=np.float32)
    p[HOP:HOP + len(x)] = x
    frames = sliding_window_view(p, NFFT)[::HOP][:nfr]
    return np.fft.rfft(frames * WIN, axis=1).astype(np.complex64)


def istft(spec, n):
    t = spec.shape[0]
    fr = np.fft.irfft(spec, NFFT, axis=1).astype(np.float32) * WIN
    out = np.zeros((t + 1) * HOP, dtype=np.float32)
    for i in range(t):
        out[i * HOP:i * HOP + NFFT] += fr[i]
    return out[HOP:HOP + n]


# ----------------------------------------------------------------- metrics
def _align(ref, est):
    n = min(len(ref), len(est))
    return np.asarray(ref[:n], np.float64), np.asarray(est[:n], np.float64)


def snr_db(ref, est):
    ref, est = _align(ref, est)
    return float(10 * np.log10((np.sum(ref ** 2) + 1e-12) / (np.sum((ref - est) ** 2) + 1e-12)))


def si_snr_db(ref, est):
    ref, est = _align(ref, est)
    ref = ref - ref.mean()
    est = est - est.mean()
    s = np.dot(est, ref) / (np.dot(ref, ref) + 1e-12) * ref
    e = est - s
    return float(10 * np.log10((np.sum(s ** 2) + 1e-12) / (np.sum(e ** 2) + 1e-12)))


def stoi_score(ref, est):
    try:
        from pystoi import stoi
        ref, est = _align(ref, est)
        return float(stoi(ref, est, SR, extended=False))
    except Exception:
        return float("nan")


def pesq_score(ref, est):
    try:
        from pesq import pesq
        ref, est = _align(ref, est)
        return float(pesq(SR, ref, est, "wb"))
    except Exception:
        return float("nan")


# --------------------------------------------------------------- baselines
def _noise_psd(p, win=63):
    """Minimum-statistics style noise PSD tracker (causal smoothing + sliding minimum)."""
    ps = signal.lfilter([0.2], [1, -0.8], p, axis=0)
    return 1.5 * minimum_filter1d(ps, size=win, axis=0, mode="nearest")


def spectral_subtraction(noisy):
    y = stft(noisy)
    p = np.abs(y) ** 2
    n = _noise_psd(p)
    mag2 = np.maximum(p - 1.0 * n, 0.05 * p)
    g = np.sqrt(mag2 / (p + 1e-12))
    return istft(y * g, len(noisy))


def wiener(noisy):
    y = stft(noisy)
    p = np.abs(y) ** 2
    n = _noise_psd(p)
    xi = np.maximum(p / (n + 1e-12) - 1.0, 1e-2)
    g = np.maximum(xi / (1.0 + xi), 0.1)
    return istft(y * g, len(noisy))


def speech_gate(contact, frame=320, ratio=0.2):
    """True where the wearer is silent (contact mic quiet) -> NLMS may adapt."""
    n = len(contact)
    k = n // frame
    if k == 0:
        return np.ones(n, bool)
    rms = np.sqrt(np.mean(contact[:k * frame].reshape(k, frame) ** 2, axis=1))
    quiet = rms < ratio * np.percentile(rms, 95)
    g = np.repeat(quiet, frame)
    return np.concatenate([g, np.repeat(quiet[-1:], n - len(g))])


def nlms(primary, ref, gate=None, taps=32, mu=0.1):
    """Two-microphone adaptive noise canceller (NLMS), adapt only when gate is True."""
    primary = np.asarray(primary, np.float64)
    r = np.concatenate([np.zeros(taps - 1), np.asarray(ref, np.float64)])
    n = len(primary)
    w = np.zeros(taps)
    out = np.zeros(n)
    for i in range(n):
        x = r[i:i + taps][::-1]
        e = primary[i] - w @ x
        out[i] = e
        if gate is None or gate[i]:
            w += mu * e * x / (x @ x + 1e-6)
    return out.astype(np.float32)


# --------------------------------------------------------------- log-mel (KWS)
KWS_SAMPLES = 16032     # -> exactly 98 frames with 512 window / 160 hop
KWS_HOP = 160


def mel_fb(n_mels=40, nfft=NFFT, sr=SR, fmin=20.0, fmax=7600.0):
    h2m = lambda f: 2595 * np.log10(1 + f / 700.0)
    m2h = lambda m: 700 * (10 ** (m / 2595.0) - 1)
    hz = m2h(np.linspace(h2m(fmin), h2m(fmax), n_mels + 2))
    f = np.linspace(0, sr / 2, nfft // 2 + 1)
    fb = np.zeros((n_mels, len(f)), np.float32)
    for i in range(n_mels):
        l, c, r = hz[i], hz[i + 1], hz[i + 2]
        fb[i] = np.maximum(0, np.minimum((f - l) / (c - l), (r - f) / (r - c)))
    return fb


_FB = mel_fb()
_HANN = np.hanning(NFFT).astype(np.float32)


def logmel(x):
    """x: 1-D audio (any length) -> (40, 98) log-mel."""
    x = np.asarray(x, np.float32)[:KWS_SAMPLES]
    x = np.pad(x, (0, KWS_SAMPLES - len(x)))
    fr = sliding_window_view(x, NFFT)[::KWS_HOP]
    p = np.abs(np.fft.rfft(fr * _HANN, axis=1)) ** 2
    return np.log(p @ _FB.T + 1e-6).T.astype(np.float32)
