"""Real-time enhancement runtime (ONNX Runtime, CPU, frame by frame with GRU state)."""
import time
import numpy as np

from .dsp import stft, istft, NFFT, HOP, NBINS, WIN, HIDDEN, LAYERS
from .paths import MODELS


def default_model(prefer_int8=True):
    i8, f32 = MODELS / "sanket_int8.onnx", MODELS / "sanket_fp32.onnx"
    if prefer_int8 and i8.exists():
        return i8
    if f32.exists():
        return f32
    if i8.exists():
        return i8
    raise FileNotFoundError("No model found in models/. Run: python -m sanket.export_onnx")


class Enhancer:
    def __init__(self, path=None, prefer_int8=True):
        import onnxruntime as ort
        self.path = path or default_model(prefer_int8)
        so = ort.SessionOptions()
        so.intra_op_num_threads = 1
        so.inter_op_num_threads = 1
        self.sess = ort.InferenceSession(str(self.path), so, providers=["CPUExecutionProvider"])
        self.times = []
        self.reset()

    def reset(self):
        self.h = np.zeros((LAYERS, 1, HIDDEN), np.float32)

    def frame_mask(self, y, c=None):
        """y, c: complex spectra of ONE frame (257,) -> complex mask (257,)"""
        x = np.zeros((1, 1, 4, NBINS), np.float32)
        x[0, 0, 0], x[0, 0, 1] = y.real, y.imag
        if c is not None:
            x[0, 0, 2], x[0, 0, 3] = c.real, c.imag
        t0 = time.perf_counter()
        m, self.h = self.sess.run(["mask", "h_out"], {"spec": x, "h_in": self.h})
        self.times.append(time.perf_counter() - t0)
        return m[0, 0, 0] + 1j * m[0, 0, 1]

    def enhance(self, noisy, contact=None):
        """Offline convenience wrapper that still runs strictly frame by frame."""
        self.reset()
        y = stft(noisy)
        c = stft(contact) if contact is not None else None
        e = np.empty_like(y)
        for i in range(len(y)):
            e[i] = y[i] * self.frame_mask(y[i], c[i] if c is not None else None)
        return istft(e, len(noisy))


class StreamEnhancer:
    """Block-wise streaming: feed HOP (256) samples, get HOP samples back.

    Output block k corresponds to input block k-1 (one hop = 16 ms algorithmic delay).
    `core` needs a frame_mask(y, c) method (Enhancer, or a stub in tests).
    """

    def __init__(self, core):
        self.core = core
        self.reset()

    def reset(self):
        self.core.reset() if hasattr(self.core, "reset") else None
        self.prev = np.zeros(HOP, np.float32)
        self.cprev = np.zeros(HOP, np.float32)
        self.tail = np.zeros(HOP, np.float32)

    def process(self, block, cblock=None):
        block = np.asarray(block, np.float32)
        frame = np.concatenate([self.prev, block])
        self.prev = block.copy()
        y = np.fft.rfft(frame * WIN)
        c = None
        if cblock is not None:
            cf = np.concatenate([self.cprev, np.asarray(cblock, np.float32)])
            self.cprev = np.asarray(cblock, np.float32).copy()
            c = np.fft.rfft(cf * WIN)
        e = y * self.core.frame_mask(y, c)
        out = np.fft.irfft(e, NFFT).astype(np.float32) * WIN
        res = self.tail + out[:HOP]
        self.tail = out[HOP:].copy()
        return res
