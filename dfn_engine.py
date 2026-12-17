"""Optional DeepFilterNet engine for relay.py  (python relay.py --engine dfn ...)

DeepFilterNet's Python API enhances whole audio arrays (48 kHz), so this wrapper runs it on sliding 1.0 s windows
every 0.5 s and keeps only the settled middle part. Cost: about 0.75 s extra delay, fine for push-to-talk voice,
not for conversation-speed talking. The first audio of each talk spurt arrives after that delay.

Install (inside your venv):
    pip install torch torchaudio -f https://download.pytorch.org/whl/cpu/torch_stable.html
    pip install deepfilternet
"""
import numpy as np
from scipy.signal import resample_poly

SR = 16000
HOP = 256                       # relay block
WIN = SR                        # 1.0 s window
STEP = SR // 2                  # run every 0.5 s
TAIL = SR // 4                  # 0.25 s of look-ahead kept after the emitted part


def load_dfn():
    """Returns a function f(x16k_float32) -> y16k_float32 (same length), or raises with a clear message."""
    try:
        import torch
        from df import enhance, init_df
    except Exception as e:                                   # noqa
        raise SystemExit("DeepFilterNet is not installed (" + str(e) + ").\nRun:\n"
                         "  pip install torch torchaudio -f https://download.pytorch.org/whl/cpu/torch_stable.html\n"
                         "  pip install deepfilternet")
    model, st, _ = init_df()
    sr = st.sr()
    up, down = sr // 1, 1
    torch.set_num_threads(2)

    def run(x):
        n = len(x)
        x48 = resample_poly(x.astype(np.float32), sr, SR).astype(np.float32)
        y = enhance(model, st, torch.from_numpy(x48).unsqueeze(0))
        y = y.squeeze(0).cpu().numpy() if hasattr(y, "cpu") else np.asarray(y).reshape(-1)
        y16 = resample_poly(y, SR, sr).astype(np.float32)
        if len(y16) < n:
            y16 = np.pad(y16, (0, n - len(y16)))
        return y16[:n]
    return run


class DfnStream:
    """Same interface as StreamEnhancer: process(256 samples) -> 256 samples (delayed, zeros until warmed up)."""

    def __init__(self, run):
        self.run = run
        self.times = []
        self.reset()

    def reset(self):
        self.inbuf = np.zeros(0, np.float32)
        self.outq = np.zeros(0, np.float32)
        self.emitted_upto = 0           # absolute sample index up to which output has been produced
        self.total_in = 0

    def process(self, block):
        self.inbuf = np.concatenate([self.inbuf, block.astype(np.float32)])
        self.total_in += len(block)
        # run when STEP new samples are available beyond what has been emitted + TAIL
        while self.total_in - self.emitted_upto >= STEP + TAIL and self.total_in >= WIN:
            start = self.total_in - len(self.inbuf)        # absolute index of inbuf[0]
            w_end = self.emitted_upto + STEP + TAIL         # window ends here (absolute)
            w_begin = max(start, w_end - WIN)
            seg = self.inbuf[w_begin - start: w_end - start]
            y = self.run(seg)
            a = self.emitted_upto - w_begin
            self.outq = np.concatenate([self.outq, y[a:a + STEP]])
            self.emitted_upto += STEP
            keep_from = self.emitted_upto - WIN
            if keep_from > start:
                self.inbuf = self.inbuf[keep_from - start:]
        if len(self.outq) >= len(block):
            out, self.outq = self.outq[:len(block)], self.outq[len(block):]
            return out
        return np.zeros(len(block), np.float32)
