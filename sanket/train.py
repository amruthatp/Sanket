"""Train the enhancement network on CPU with a wall-clock budget.

  python -m sanket.train --minutes 25
Checkpoints: checkpoints/last.pt and checkpoints/best.pt (best validation SI-SNR).
"""
import argparse
import os
import queue
import threading
import time

import numpy as np
import torch

from . import tdsp
from .data import SpeechBank, NoiseBank, make_example
from .dsp import SR
from .model import SanketNet, apply_mask_t, HIDDEN, LAYERS, CH
from .paths import CKPT


def to_batch(examples):
    f = lambda k: torch.from_numpy(np.stack([e[k] for e in examples]).astype(np.float32))
    return f("clean"), f("noisy"), f("contact")


def forward_wave(model, noisy, contact, contact_drop=0.0):
    n = noisy.shape[1]
    if contact_drop > 0:
        drop = torch.rand(noisy.shape[0], 1) < contact_drop
        contact = contact.masked_fill(drop, 0.0)
    y = tdsp.stft_t(noisy)
    c = tdsp.stft_t(contact)
    x = torch.stack([y.real, y.imag, c.real, c.imag], dim=2)
    m, _ = model(x)
    return tdsp.istft_t(apply_mask_t(y, m), n)


def producer(q, stop, seed, bs, n):
    rng = np.random.default_rng(seed)
    sp, nb = SpeechBank("train"), NoiseBank("train")
    while not stop.is_set():
        q.put(to_batch([make_example(rng, n, sp, nb) for _ in range(bs)]))


@torch.no_grad()
def validate(model, val, contact_drop=0.0):
    model.eval()
    clean, noisy, contact = val
    est = forward_wave(model, noisy, contact, contact_drop=contact_drop)
    model.train()
    return float(tdsp.si_snr_t(est, clean).mean()), float(tdsp.si_snr_t(noisy, clean).mean())


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--minutes", type=float, default=25)
    ap.add_argument("--batch", type=int, default=16)
    ap.add_argument("--seconds", type=float, default=2.0, help="training clip length")
    ap.add_argument("--lr", type=float, default=1e-3)
    ap.add_argument("--resume", action="store_true")
    ap.add_argument("--threads", type=int, default=min(8, os.cpu_count() or 4))
    ap.add_argument("--contact-drop", type=float, default=1.0,
                    help="share of training examples with the contact mic zeroed. 1.0 = no contact mic (YOUR hardware)")
    a = ap.parse_args()

    torch.set_num_threads(a.threads)
    torch.manual_seed(0)
    n = int(a.seconds * SR)
    model = SanketNet()
    opt = torch.optim.Adam(model.parameters(), lr=a.lr)
    step = 0
    best = -1e9
    if a.resume and (CKPT / "last.pt").exists():
        ck = torch.load(CKPT / "last.pt", map_location="cpu")
        model.load_state_dict(ck["model"])
        step, best = ck["step"], ck["val"]
        print(f"resumed from step {step}")
    print(f"parameters: {sum(p.numel() for p in model.parameters()) / 1e6:.2f} M, threads={a.threads}")

    vr = np.random.default_rng(777)
    vs, vn = SpeechBank("val"), NoiseBank("val")
    val = to_batch([make_example(vr, n, vs, vn) for _ in range(24)])

    q = queue.Queue(maxsize=6)
    stop = threading.Event()
    th = threading.Thread(target=producer, args=(q, stop, 1234 + step, a.batch, n), daemon=True)
    th.start()

    budget = a.minutes * 60
    t0 = time.time()
    run_loss = 0.0
    model.train()
    while True:
        el = time.time() - t0
        if el > budget:
            break
        lr = a.lr * 0.5 * (1 + np.cos(np.pi * el / budget)) + 1e-5
        for g in opt.param_groups:
            g["lr"] = lr
        clean, noisy, contact = q.get()
        est = forward_wave(model, noisy, contact, contact_drop=a.contact_drop)
        loss = tdsp.mrstft_loss(est, clean) - 0.05 * tdsp.si_snr_t(est, clean).mean()
        opt.zero_grad()
        loss.backward()
        torch.nn.utils.clip_grad_norm_(model.parameters(), 5.0)
        opt.step()
        step += 1
        run_loss = 0.98 * run_loss + 0.02 * float(loss) if step > 1 else float(loss)
        if step % 50 == 0:
            print(f"step {step:5d}  loss {run_loss:7.3f}  lr {lr:.5f}  {el / 60:5.1f} min", flush=True)
        if step % 250 == 0:
            v, base = validate(model, val, a.contact_drop)
            ck = dict(model=model.state_dict(), step=step, val=v,
                      cfg=dict(hidden=HIDDEN, layers=LAYERS, ch=CH))
            torch.save(ck, CKPT / "last.pt")
            if v > best:
                best = v
                torch.save(ck, CKPT / "best.pt")
            print(f"   validation SI-SNR: noisy {base:6.2f} dB -> enhanced {v:6.2f} dB  (best {best:6.2f})", flush=True)

    stop.set()
    v, base = validate(model, val, a.contact_drop)
    ck = dict(model=model.state_dict(), step=step, val=v, cfg=dict(hidden=HIDDEN, layers=LAYERS, ch=CH))
    torch.save(ck, CKPT / "last.pt")
    if v > best:
        best = v
        torch.save(ck, CKPT / "best.pt")
    print(f"done. steps={step}  final validation SI-SNR {v:.2f} dB (noisy {base:.2f} dB), best {best:.2f} dB")
    print("next: python -m sanket.export_onnx")


if __name__ == "__main__":
    main()
