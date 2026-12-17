"""Objective check of the relay recordings (no listening needed).

Run after:  python relay.py --record   (speak with background noise, then Ctrl+C)
    python analyze_relay.py

For each node it reports the microphone level, clipping, noise floor and an estimated SNR improvement of
what the relay sent out, and then re-runs the model on the recorded microphone audio at several input levels
to find the level the model cleans best. The answer tells you whether to change MIC_SHIFT in config.h.
"""
import glob
import os
import sys
import wave

import numpy as np

from sanket.dsp import HOP
from sanket.enhancer import Enhancer, StreamEnhancer

FRAME = 320  # 20 ms


def read(p):
    with wave.open(p) as w:
        return np.frombuffer(w.readframes(w.getnframes()), "<i2").astype(np.float32) / 32768.0


def db(v):
    return 20 * np.log10(v + 1e-9)


def frame_rms(x):
    n = len(x) // FRAME
    f = x[: n * FRAME].reshape(n, FRAME).astype(np.float64)
    return np.sqrt(np.mean(f ** 2, axis=1))


def stats(x):
    r = frame_rms(x)
    return {
        "dur": len(x) / 16000, "peak": float(np.max(np.abs(x))), "dc": float(np.mean(x)),
        "rms_db": db(float(np.sqrt(np.mean(x.astype(np.float64) ** 2)))),
        "clip": 100.0 * float(np.mean(np.abs(x) >= 0.98)),
        "floor": db(float(np.percentile(r, 10))), "speech": db(float(np.percentile(r, 90))),
    }


def snr(s):
    return s["speech"] - s["floor"]


def run_model(x):
    se = StreamEnhancer(Enhancer())
    out = [se.process(x[i:i + HOP].astype(np.float32)) for i in range(0, len(x) - HOP + 1, HOP)]
    return np.concatenate(out) if out else np.zeros(0, np.float32)


def main():
    folder = sys.argv[1] if len(sys.argv) > 1 else "relay_rec"
    found = False
    for raw_path in sorted(glob.glob(os.path.join(folder, "*_received_raw.wav"))):
        name = os.path.basename(raw_path).split("_")[0]
        enh_path = raw_path.replace("_received_raw", "_enhanced_out")
        raw = read(raw_path)
        if len(raw) < 16000 * 3:
            print(f"node {name}: recording too short ({len(raw)/16000:.1f} s), record at least 10 s of talking with noise\n")
            continue
        found = True
        sr_ = stats(raw)
        print(f"===== node {name}  ({sr_['dur']:.1f} s) =====")
        print(f"microphone as received : level {sr_['rms_db']:.0f} dBFS, peak {sr_['peak']:.2f}, clipping {sr_['clip']:.1f} %, "
              f"DC {sr_['dc']:+.3f}, noise floor {sr_['floor']:.0f} dB, speech {sr_['speech']:.0f} dB, SNR ~{snr(sr_):.0f} dB")
        if os.path.exists(enh_path):
            enh = read(enh_path)
            se_ = stats(enh)
            print(f"relay output           : noise floor {se_['floor']:.0f} dB, speech {se_['speech']:.0f} dB, SNR ~{snr(se_):.0f} dB  "
                  f"=> estimated SNR improvement {snr(se_) - snr(sr_):+.1f} dB")
        # level sweep
        print("model run at other microphone levels (offline, same recording):")
        best = None
        for g in (-18, -12, -6, 0, 6):
            x = np.clip(raw * 10 ** (g / 20), -1, 1).astype(np.float32)
            y = run_model(x)
            sx, sy = stats(x), stats(y)
            imp = snr(sy) - snr(sx)
            keep = sy["speech"] - sx["speech"]          # how much the model lowers the speech (0 = none)
            score = imp + min(0.0, keep + 6.0)          # losing more than 6 dB of speech is penalised dB for dB
            if best is None or score > best[2]:
                best = (g, imp, score)
            print(f"   input {g:+3d} dB ({sx['rms_db']:.0f} dBFS, clipping {sx['clip']:.1f} %) -> SNR improvement {imp:+5.1f} dB, "
                  f"speech level change {keep:+5.1f} dB, output speech {sy['speech']:.0f} dB")
        g = best[0]
        print(f"best input level for the model: {g:+d} dB relative to now (judged on SNR gain without killing the speech)")
        if abs(g) >= 3:
            step = int(round(-g / 6.0))
            word = "LESS" if g < 0 else "MORE"
            print(f"=> the microphone needs {word} gain: change MIC_SHIFT by {step:+d} in config.h "
                  f"(each step = 6 dB; larger MIC_SHIFT = less gain), upload both nodes, record again.")
        else:
            print("=> microphone level is fine for the model.")
        if sr_["clip"] > 1.0:
            print("!! the microphone is clipping (>1 %). Increase MIC_SHIFT until clipping is under 1 %.")
        if best[1] < 3:
            print("!! even at the best level the model improves SNR by less than 3 dB on this noise: the noise is of a type the "
                  "model was not trained on. This needs retraining on real noise (see the Colab plan), not a settings change.")
        print()
    if not found:
        print("no recordings found. Run  python relay.py --record , talk for 10+ seconds, press Ctrl+C, then run this again.")


if __name__ == "__main__":
    main()
