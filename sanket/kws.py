"""8-word keyword spotter (depthwise-separable CNN on 40-band log-mel), CPU only.

  python -m sanket.kws record --n 30     # record your own voice (about 8 minutes)
  python -m sanket.kws train             # trains + exports models/kws.onnx
Words: MAYDAY MEDIC FIRE HELP STATUS OK CANCEL SOS  (+ 'background' class, built automatically)
"""
import argparse
import json
import time

import numpy as np

from .data import SpeechBank, NoiseBank, _read_audio, synth_noise, NOISE_TYPES, synth_speech
from .dsp import SR, KWS_SAMPLES, logmel
from .paths import DATA, MODELS

WORDS = ["mayday", "medic", "fire", "help", "status", "ok", "cancel", "sos"]
CLASSES = WORDS + ["background"]


def record(n_per):
    import sounddevice as sd
    import soundfile as sf
    for w in WORDS:
        d = DATA / "kws" / w
        d.mkdir(parents=True, exist_ok=True)
        have = len(list(d.glob("*.wav")))
        print(f"\n=== word: {w.upper()} ({have} already recorded) ===")
        for i in range(have, n_per):
            input(f"  [{i + 1}/{n_per}] press Enter, then say '{w.upper()}' immediately... ")
            x = sd.rec(int(1.4 * SR), samplerate=SR, channels=1, dtype="float32")
            sd.wait()
            x = x[:, 0]
            c = int(np.argmax(np.convolve(np.abs(x), np.ones(1600) / 1600, mode="same")))   # loudest point
            s = max(0, min(len(x) - SR, c - SR // 2))
            sf.write(str(d / f"{int(time.time() * 1000)}.wav"), x[s:s + SR], SR)
    print("done recording")


def _fit(x, n=SR):
    out = np.zeros(n, np.float32)
    m = min(n, len(x))
    out[:m] = x[:m]
    return out


def _augment(x, rng):
    x = np.roll(x, int(rng.integers(-1600, 1600)))
    x = x * rng.uniform(0.4, 1.5)
    kind = NOISE_TYPES[int(rng.integers(len(NOISE_TYPES)))]
    nz = synth_noise(kind, len(x), rng)
    snr = rng.uniform(5, 25)
    r = np.sqrt(np.mean(x ** 2) + 1e-9)
    return np.clip(x + nz * r / 10 ** (snr / 20), -1, 1).astype(np.float32)


def build_dataset(rng, aug=12):
    tr, te = [], []
    for ci, w in enumerate(WORDS):
        files = sorted((DATA / "kws" / w).glob("*.wav"))
        if len(files) < 10:
            raise SystemExit(f"need at least 10 recordings of '{w}' in data/kws/{w} (run: python -m sanket.kws record)")
        clips = [_fit(_read_audio(f)) for f in files]
        k = max(2, int(0.2 * len(clips)))
        te += [(c, ci) for c in clips[-k:]]
        for c in clips[:-k]:
            tr.append((c, ci))
            tr += [(_augment(c, rng), ci) for _ in range(aug)]
    nbg = max(60, len(tr) // 8)
    bg = []
    for i in range(nbg):          # background: noise only, or non-command speech-like sounds
        if i % 2:
            bg.append(synth_noise(NOISE_TYPES[int(rng.integers(7))], SR, rng) * rng.uniform(0.02, 0.4))
        else:
            bg.append(synth_speech(SR, rng))
    tr += [(b.astype(np.float32), len(WORDS)) for b in bg[:int(.8 * nbg)]]
    te += [(b.astype(np.float32), len(WORDS)) for b in bg[int(.8 * nbg):]]
    return tr, te


def feats(items):
    x = np.stack([logmel(c) for c, _ in items])[:, None]
    y = np.array([l for _, l in items], dtype=np.int64)
    return x.astype(np.float32), y


def make_net():
    import torch.nn as nn

    class DS(nn.Module):
        def __init__(self, c):
            super().__init__()
            self.dw = nn.Sequential(nn.Conv2d(c, c, 3, padding=1, groups=c), nn.BatchNorm2d(c), nn.ReLU())
            self.pw = nn.Sequential(nn.Conv2d(c, c, 1), nn.BatchNorm2d(c), nn.ReLU())

        def forward(self, x):
            return self.pw(self.dw(x))

    return nn.Sequential(nn.Conv2d(1, 32, 5, stride=2, padding=2), nn.BatchNorm2d(32), nn.ReLU(),
                         DS(32), DS(32), DS(32), nn.AdaptiveAvgPool2d(1), nn.Flatten(),
                         nn.Dropout(0.2), nn.Linear(32, len(CLASSES)))


def train(epochs=40):
    import torch
    torch.manual_seed(0)
    rng = np.random.default_rng(0)
    tr, te = build_dataset(rng)
    xtr, ytr = feats(tr)
    xte, yte = feats(te)
    mu, sd_ = float(xtr.mean()), float(xtr.std() + 1e-6)
    xtr, xte = (xtr - mu) / sd_, (xte - mu) / sd_
    net = make_net()
    opt = torch.optim.Adam(net.parameters(), 2e-3)
    xt, yt = torch.from_numpy(xtr), torch.from_numpy(ytr)
    for ep in range(epochs):
        net.train()
        perm = torch.randperm(len(xt))
        for i in range(0, len(xt), 64):
            idx = perm[i:i + 64]
            loss = torch.nn.functional.cross_entropy(net(xt[idx]), yt[idx])
            opt.zero_grad()
            loss.backward()
            opt.step()
        if ep % 5 == 4 or ep == epochs - 1:
            net.eval()
            with torch.no_grad():
                acc = (net(torch.from_numpy(xte)).argmax(1).numpy() == yte).mean()
            print(f"epoch {ep + 1:3d}  loss {float(loss):.3f}  held-out accuracy {acc * 100:5.1f} %", flush=True)
    net.eval()
    dummy = torch.zeros(1, 1, 40, 98)
    path = MODELS / "kws.onnx"
    try:
        torch.onnx.export(net, dummy, str(path), input_names=["mel"], output_names=["logits"],
                          opset_version=13, dynamo=False)
    except TypeError:
        torch.onnx.export(net, dummy, str(path), input_names=["mel"], output_names=["logits"], opset_version=13)
    (MODELS / "kws.json").write_text(json.dumps(dict(mean=mu, std=sd_, classes=CLASSES, accuracy=float(acc))))
    print("saved", path)


class KwsRuntime:
    def __init__(self):
        import onnxruntime as ort
        self.sess = ort.InferenceSession(str(MODELS / "kws.onnx"), providers=["CPUExecutionProvider"])
        m = json.loads((MODELS / "kws.json").read_text())
        self.mu, self.sd = m["mean"], m["std"]

    def predict(self, x):
        f = ((logmel(_fit(np.asarray(x, np.float32), KWS_SAMPLES)) - self.mu) / self.sd)[None, None].astype(np.float32)
        z = self.sess.run(["logits"], {"mel": f})[0][0]
        p = np.exp(z - z.max())
        p /= p.sum()
        i = int(p.argmax())
        return CLASSES[i], float(p[i])


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["record", "train"])
    ap.add_argument("--n", type=int, default=30)
    ap.add_argument("--epochs", type=int, default=40)
    a = ap.parse_args()
    record(a.n) if a.cmd == "record" else train(a.epochs)
