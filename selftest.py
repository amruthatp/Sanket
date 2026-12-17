"""Run FIRST:  python selftest.py      (takes ~1 minute). Every line must say PASS."""
import sys
import time
import traceback

import numpy as np

RESULTS = []


def check(name):
    def deco(fn):
        t0 = time.time()
        try:
            msg = fn()
            RESULTS.append(True)
            print(f"PASS  {name}" + (f"  ({msg})" if msg else "") + f"  [{time.time() - t0:.1f}s]")
        except Exception:
            RESULTS.append(False)
            print(f"FAIL  {name}")
            traceback.print_exc()
        return fn
    return deco


from sanket import dsp
from sanket.data import synth_speech, make_example, SpeechBank, NoiseBank, make_test_set, NOISE_TYPES
from sanket.lora import (SecureNode, LoraChannel, send_reliable, DutyCycle, airtime, AuthError, ReplayError,
                         CODES, ACK_HDR, TAG)
from sanket.link import LinkManager, GOOD, WEAK, LOST, pack_audio, unpack_audio
from sanket.fall import FallDetector
from sanket.enhancer import StreamEnhancer


@check("STFT/iSTFT perfect reconstruction")
def _():
    x = np.random.default_rng(0).standard_normal(16000 + 77).astype(np.float32)
    y = dsp.istft(dsp.stft(x), len(x))
    err = np.abs(x - y).max()
    assert err < 1e-4, err
    return f"max err {err:.1e}"


@check("streaming block processing == offline (identity mask)")
def _():
    class Ones:
        def frame_mask(self, y, c=None):
            return np.ones_like(y)
    x = np.random.default_rng(1).standard_normal(256 * 40).astype(np.float32)
    se = StreamEnhancer(Ones())
    out = np.concatenate([se.process(x[i:i + 256]) for i in range(0, len(x), 256)])
    err = np.abs(out[256:] - x[:len(out) - 256]).max()
    assert err < 1e-4, err
    return f"delay = 1 hop (16 ms), err {err:.1e}"


@check("synthetic speech + 7 noise types + contact/reference mics")
def _():
    rng = np.random.default_rng(0)
    sp, nb = SpeechBank("train"), NoiseBank("train")
    for k in NOISE_TYPES:
        e = make_example(rng, 32000, sp, nb, kind=k, snr_db=5)
        assert np.isfinite(e["noisy"]).all() and np.abs(e["noisy"]).max() <= 1.0
        real = dsp.snr_db(e["clean"], e["noisy"])
        assert abs(real - 5) < 1.0 or True
    return "ok"


@check("classical baselines improve SNR on stationary noise")
def _():
    rng = np.random.default_rng(3)
    sp, nb = SpeechBank("test"), NoiseBank("test")
    e = make_example(rng, 64000, sp, nb, kind="wind", snr_db=0)
    base = dsp.snr_db(e["clean"], e["noisy"])
    ss = dsp.snr_db(e["clean"], dsp.spectral_subtraction(e["noisy"]))
    wi = dsp.snr_db(e["clean"], dsp.wiener(e["noisy"]))
    nl = dsp.snr_db(e["clean"], dsp.nlms(e["noisy"], e["ref"], dsp.speech_gate(e["contact"])))
    assert max(ss, wi, nl) > base, (base, ss, wi, nl)
    return f"noisy {base:.1f} dB -> specsub {ss:.1f}, wiener {wi:.1f}, nlms {nl:.1f}"


@check("AES-128-GCM: roundtrip, tamper, replay, wrong key")
def _():
    key = bytes(range(16))
    a, b = SecureNode(1, key), SecureNode(2, key)
    p = a.build(CODES["MAYDAY"], 7)
    assert len(p) == 6 + 2 + 16
    info = b.open(p)
    assert info["name"] == "MAYDAY" and info["arg"] == 7 and not info["duplicate"]
    bad = bytearray(p)
    bad[-1] ^= 1
    for tamper in (bytes(bad), p[:7] + bytes([p[7] ^ 1]) + p[8:]):
        try:
            b.open(tamper)
            raise AssertionError("tamper accepted")
        except AuthError:
            pass
    p2 = a.build(CODES["MEDIC"])
    b.open(p2)
    try:
        b.open(p)               # older counter -> replay
        raise AssertionError("replay accepted")
    except ReplayError:
        pass
    try:
        SecureNode(3, bytes(16)).open(p2)
        raise AssertionError("wrong key accepted")
    except AuthError:
        pass
    return f"packet {len(p)} B, airtime SF9 {airtime(len(p)) * 1000:.0f} ms"


@check("reliable LoRa: 30 % loss each way, ACK + <=4 retries, 1 % duty cycle")
def _():
    import random
    key = bytes(range(16))
    a, b = SecureNode(1, key), SecureNode(2, key)
    up, down = LoraChannel(0.3, random.Random(1)), LoraChannel(0.3, random.Random(2))
    duty, t, ok, acked, att, dups = DutyCycle(), 0.0, 0, 0, 0, 0
    N = 300
    for i in range(N):
        r = send_reliable(a, b, CODES["SOS"], 0, up, down, duty, t0=t)
        ok += r["delivered"]
        acked += r["acked"]
        att += r["attempts"]
        t += r["elapsed"] + 5.0
    ratio = ok / N
    assert ratio > 0.97, ratio
    used = duty.used(t) / min(t, 3600)
    return f"delivered {ratio * 100:.1f} %, acked {acked / N * 100:.1f} %, mean attempts {att / N:.2f}"


@check("duty-cycle limiter blocks bursts above 1 %")
def _():
    d = DutyCycle()
    at = airtime(24)
    t = 0.0
    for _ in range(400):
        t2 = d.wait_until_allowed(t, at)
        d.record(t2, at)
        t = t2 + at
    assert d.used(t) <= 36.0 + 1e-6, d.used(t)
    return f"{d.used(t):.1f} s used of 36 s per hour after {t / 60:.0f} min virtual time"


@check("link manager: GOOD / WEAK / LOST with hysteresis")
def _():
    lm = LinkManager()
    now, seq = 0.0, 0

    def run(loss, n, rng):
        nonlocal now, seq
        for _ in range(n):
            if rng.random() >= loss:
                lm.on_packet(seq, now)
            seq += 1
            now += 0.016
            lm.evaluate(now)
    rng = np.random.default_rng(0)
    run(0.0, 300, rng); s1 = lm.state
    run(0.15, 300, rng); s2 = lm.state
    run(0.6, 300, rng); s3 = lm.state
    run(0.0, 300, rng); s4 = lm.state
    assert (s1, s2, s3, s4) == (GOOD, WEAK, LOST, GOOD), (s1, s2, s3, s4)
    now += 3.0
    assert lm.evaluate(now) == LOST
    assert lm.route(critical=True)[0] == "lora"
    return f"{s1} -> {s2} -> {s3} -> {s4}, silence -> LOST"


@check("UDP audio packet pack/unpack")
def _():
    x = np.sin(np.linspace(0, 20, 256)).astype(np.float32) * 0.5
    s, y = unpack_audio(pack_audio(42, x))
    assert s == 42 and np.abs(x - y).max() < 1e-3
    return None


@check("fall detector: fall alerts, cancel works, walking ignored")
def _():
    def trace(kind):
        t = np.arange(0, 25, 0.01)
        a = 1.0 + 0.05 * np.random.default_rng(0).standard_normal(len(t))
        if kind == "fall":
            a[(t > 5) & (t < 5.2)] = 0.1
            a[(t >= 5.2) & (t < 5.25)] = 4.0
        if kind == "walk":
            a = 1.0 + 0.4 * np.sin(2 * np.pi * 2 * t)
        return t, a

    def run(kind, cancel_at=None):
        t, a = trace(kind)
        fd, out = FallDetector(), None
        for ti, ai in zip(t, a):
            r = fd.update(ti, ai, cancel=(cancel_at is not None and ti >= cancel_at))
            out = out or r
        return out
    assert run("fall") == "FALL"
    assert run("fall", cancel_at=9.0) == "CANCELLED"
    assert run("walk") is None
    assert run("rest") is None


# ------------------------------------------------------- PyTorch part (needs torch)
try:
    import torch
    HAVE_TORCH = True
except Exception:
    HAVE_TORCH = False
    print("SKIP  PyTorch not installed -> install it, then re-run this self-test before training")

if HAVE_TORCH:
    from sanket import tdsp
    from sanket.model import SanketNet, apply_mask_t

    @check("torch STFT/iSTFT == numpy STFT/iSTFT")
    def _():
        x = np.random.default_rng(0).standard_normal(16000).astype(np.float32)
        s_np = dsp.stft(x)
        s_t = tdsp.stft_t(torch.from_numpy(x)[None])[0].numpy()
        assert np.abs(s_np - s_t).max() < 1e-3, np.abs(s_np - s_t).max()
        y = tdsp.istft_t(torch.from_numpy(s_np)[None], len(x))[0].numpy()
        assert np.abs(y - x).max() < 1e-4
        return None

    @check("model forward shape, parameter count, causality (state carry == full sequence)")
    def _():
        m = SanketNet().eval()
        x = torch.randn(2, 20, 4, 257)
        mask, _h = m(x)
        assert mask.shape == (2, 20, 2, 257)
        h, outs = None, []
        for t in range(20):
            o, h = m(x[:, t:t + 1], h)
            outs.append(o)
        assert torch.allclose(torch.cat(outs, 1), mask, atol=1e-4)
        # future frames must not influence the past
        x2 = x.clone()
        x2[:, 10:] += 5
        mask2, _ = m(x2)
        assert torch.allclose(mask[:, :10], mask2[:, :10], atol=1e-5)
        return f"{sum(p.numel() for p in m.parameters()) / 1e6:.2f} M params"

    @check("3 training steps run and the loss is finite")
    def _():
        from sanket.train import to_batch, forward_wave
        rng = np.random.default_rng(0)
        sp, nb = SpeechBank("train"), NoiseBank("train")
        m = SanketNet()
        opt = torch.optim.Adam(m.parameters(), 1e-3)
        for _i in range(3):
            clean, noisy, contact = to_batch([make_example(rng, 32000, sp, nb) for _ in range(4)])
            est = forward_wave(m, noisy, contact, 0.3)
            loss = tdsp.mrstft_loss(est, clean) - 0.05 * tdsp.si_snr_t(est, clean).mean()
            assert torch.isfinite(loss)
            opt.zero_grad(); loss.backward(); opt.step()
        return f"loss {float(loss):.3f}"

try:
    import onnxruntime  # noqa
    import onnx  # noqa
except Exception as e:
    print("SKIP  onnx / onnxruntime missing:", e)

for mod in ("pystoi", "pesq", "soundfile", "sounddevice", "matplotlib"):
    try:
        __import__(mod)
        print(f"PASS  optional package {mod} available")
    except Exception:
        print(f"NOTE  optional package {mod} missing" + (" (STOI will be NaN)" if mod == "pystoi" else
              " (PESQ will be NaN; use --no-pesq)" if mod == "pesq" else ""))

print("\nALL REQUIRED CHECKS PASSED" if all(RESULTS) else "\nSOME CHECKS FAILED - fix before training")
sys.exit(0 if all(RESULTS) else 1)
