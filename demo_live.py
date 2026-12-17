
"""Live SANKET demo: microphone -> neural enhancement -> post-filter -> headphones."""

import argparse
import queue
import time

import numpy as np
import sounddevice as sd

from sanket.dsp import SR, HOP
from sanket.enhancer import Enhancer, StreamEnhancer
from sanket.postfilter import PostFilter
from sanket.lora import (
    SecureNode, LoraChannel, send_reliable,
    DutyCycle, CODES, load_or_create_key
)
from sanket.paths import KEYS, MODELS


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--list", action="store_true")
    ap.add_argument("--seconds", type=float, default=20)
    ap.add_argument("--play", action="store_true")
    ap.add_argument("--save", default=None)
    ap.add_argument("--send", default=None)
    ap.add_argument("--device", default="2")
    ap.add_argument("--output-device", type=int, default=4)
    ap.add_argument("--lora-loss", type=float, default=0.3)
    a = ap.parse_args()

    if a.list:
        print(sd.query_devices())
        return

    input_device = int(a.device)
    output_device = a.output_device

    se = StreamEnhancer(Enhancer())
    post = PostFilter(sr=SR, mix=0.1, gain=3.0)

    print("model:", se.core.path.name)
    print("microphone:", sd.query_devices(input_device)["name"])
    print("headphones:", sd.query_devices(output_device)["name"])

    sender = None
    if a.send:
        from sanket.link import UdpSender
        h, p = a.send.split(":")
        sender = UdpSender(h, int(p))

    kws = None
    if (MODELS / "kws.onnx").exists():
        from sanket.kws import KwsRuntime
        kws = KwsRuntime()
        print("keyword spotter active")

    key = load_or_create_key(KEYS / "psk.hex")
    a_node = SecureNode(1, key, KEYS / "node1_counter.json")
    b_node = SecureNode(2, key, KEYS / "node2_counter.json")
    duty = DutyCycle()
    up, down = LoraChannel(a.lora_loss), LoraChannel(a.lora_loss)

    q = queue.Queue()
    out_chunks = []
    ring = np.zeros(SR, np.float32)

    def cb(indata, outdata, frames, tinfo, status):
        enhanced = se.process(indata[:, 0])
        y = post(enhanced, indata[:, 0])
        outdata[:] = y.reshape(-1, 1) if a.play else 0.0
        q.put(y.copy())

    t_end = time.time() + a.seconds
    last_kw, n = 0.0, 0

    print("running... speak (Ctrl+C to stop)")

    with sd.Stream(
        samplerate=SR,
        blocksize=HOP,
        channels=(1, 1),
        dtype="float32",
        callback=cb,
        device=(input_device, output_device),
        latency="low"
    ):
        try:
            while time.time() < t_end:
                try:
                    y = q.get(timeout=0.5)
                except queue.Empty:
                    continue

                out_chunks.append(y)
                n += 1
                ring = np.concatenate([ring[HOP:], y])

                if sender:
                    sender.send(y)

                if (
                    kws and n % 16 == 0
                    and np.sqrt(np.mean(ring ** 2)) > 0.01
                    and time.time() - last_kw > 2
                ):
                    word, p = kws.predict(ring)

                    if word != "background" and p > 0.85:
                        last_kw = time.time()
                        r = send_reliable(
                            a_node, b_node,
                            CODES[word.upper()], 0,
                            up, down, duty
                        )
                        print(
                            f"keyword {word.upper()} ({p:.2f}) "
                            f"-> LoRa: delivered={r['delivered']} "
                            f"acked={r['acked']} attempts={r['attempts']}"
                        )

        except KeyboardInterrupt:
            pass

    t = np.array(se.core.times) * 1000

    if len(t):
        print(
            f"model compute per 16 ms frame: "
            f"median {np.median(t):.3f} ms, "
            f"p99 {np.percentile(t, 99):.3f} ms"
        )

    if a.save and out_chunks:
        import soundfile as sf
        sf.write(a.save, np.concatenate(out_chunks), SR)
        print("saved", a.save)


if __name__ == "__main__":
    main()
