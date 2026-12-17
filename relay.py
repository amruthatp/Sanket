"""SANKET AI voice relay (laptop).

Two ESP32 nodes send their microphone audio to this laptop over Wi-Fi/UDP. The laptop removes the noise
with the SANKET neural model (+ post-filter), levels the speech (speech-gated AGC), and forwards the cleaned
audio to the OTHER node's speaker.  Result: two-way wireless voice with AI noise cancellation.

Network: join the laptop to the Node A Wi-Fi network (SANKET-NET).  Node A = 192.168.4.1, Node B = 192.168.4.50.

    python relay.py                       # normal run (gate + AGC on)
    python relay.py --record              # also save relay_rec/*.wav (raw received + enhanced sent) for checking
    python relay.py --serial COM5         # also spot emergency keywords and send them over REAL LoRa via the ESP32 on COM5
    python relay.py --stub                # no AI (identity): only for testing the network path

If the relay is not running the nodes automatically fall back to DIRECT node-to-node voice.
"""
import argparse
import socket
import threading
import time
from pathlib import Path

import numpy as np

from sanket.dsp import HOP, NBINS
from sanket.enhancer import Enhancer, StreamEnhancer
from sanket.link import pack_audio, unpack_audio
from sanket.postfilter import PostFilter

PORT_FROM_AI = 4211   # relay -> node (enhanced audio)
PORT_TO_AI = 4212     # node -> relay (raw audio)
PORT_HELLO = 4213     # relay -> node ("I am here")


def db(x):
    return 20 * np.log10(max(float(x), 1e-6))


class IdentityCore:
    """Used with --stub / in tests: passes audio through unchanged (mask = 1)."""

    def reset(self):
        pass

    def frame_mask(self, y, c=None):
        return np.ones(NBINS, np.complex64)


class NodeStream:
    def __init__(self, name, ip, core_factory, mix, gain, gate, hang, agc, record, in_target=0.08, margin=3.0, dfn_run=None):
        self.name, self.ip = name, ip
        if dfn_run is not None:
            from dfn_engine import DfnStream
            self.core = IdentityCore()
            self.se = DfnStream(dfn_run)
        else:
            self.core = core_factory()
            self.se = StreamEnhancer(self.core)
        self.post = PostFilter(sr=16000, mix=mix, gain=gain)
        self.gate, self.hang, self.agc, self.margin = gate, hang, agc, margin
        self.buf = np.zeros(0, np.float32)
        self.prev_raw = np.zeros(HOP, np.float32)
        self.out_seq = 0
        self.last_rx = 0.0
        self.rx_pkts = 0
        self.lost = 0
        self.hi_seq = None
        self.hang_left = 0
        self.in_target, self.in_est, self.in_gain = in_target, 0.0, 1.0
        self.floor = 0.0
        self.est = 0.0           # smoothed speech level (rms) of enhanced output while the gate is open
        self.agc_gain = 1.0
        self.reachable = False
        self.rec_raw, self.rec_out, self.rec_enh = ([] if record else None), ([] if record else None), ([] if record else None)
        self.reset_stats()

    def reset_stats(self):
        self.blocks = self.passed = self.clipped = self.total = 0
        self.sum_in = self.sum_out = 0.0

    def feed(self, seq, x, now):
        """Returns the list of enhanced blocks that should be forwarded (silent/noise-only blocks are dropped)."""
        if self.hi_seq is not None and seq > self.hi_seq + 1:
            self.lost += seq - self.hi_seq - 1
        if self.hi_seq is None or seq > self.hi_seq:
            self.hi_seq = seq
        if now - self.last_rx > 2.0:          # new talk spurt: forget stale neural-network state
            self.se.reset()
            self.prev_raw = np.zeros(HOP, np.float32)
            self.buf = np.zeros(0, np.float32)
            self.hang_left = 0
        self.last_rx = now
        self.rx_pkts += 1
        self.buf = np.concatenate([self.buf, x])
        out = []
        while len(self.buf) >= HOP:
            raw, self.buf = self.buf[:HOP], self.buf[HOP:]
            r_in = float(np.sqrt(np.mean(raw ** 2)))
            # input levelling: the model was trained on speech around 0.05-0.15 RMS; a hot microphone (RMS 0.4+) is out of range
            if self.in_target > 0:
                if r_in > 0.003:
                    self.in_est = r_in if self.in_est == 0 else (0.7 * self.in_est + 0.3 * r_in if r_in > self.in_est else 0.98 * self.in_est + 0.02 * r_in)
                want = float(np.clip(self.in_target / max(self.in_est, 1e-4), 0.05, 4.0))
                self.in_gain *= float(np.clip(want / self.in_gain, 0.97, 1.03))
            xin = np.clip(raw * self.in_gain, -1.0, 1.0).astype(np.float32)
            enh = self.se.process(xin)
            y = self.post(enh, self.prev_raw).astype(np.float32)   # output block k belongs to input block k-1
            self.prev_raw = xin
            r_y = float(np.sqrt(np.mean(y ** 2)))
            self.blocks += 1
            self.sum_in += r_in * r_in
            self.sum_out += r_y * r_y
            self.total += len(y)
            self.clipped += int(np.sum(np.abs(raw) >= 0.97))
            if self.rec_raw is not None:
                self.rec_raw.append(raw.copy())
                self.rec_enh.append(y.copy())          # enhanced, before gate and AGC: same time base as the raw recording
            # speech gate on the ENHANCED signal: noise the model removed is not forwarded
            # adaptive floor of the enhanced signal (minimum tracking): steady residual noise sits at the floor and stays closed
            if r_y > 1e-4 and (self.floor == 0.0 or r_y < self.floor):
                self.floor = r_y
            elif self.floor > 0:
                self.floor *= 1.004
            speech = r_y > max(self.gate, self.floor * self.margin)
            if speech:
                self.hang_left = self.hang
            elif self.hang_left > 0:
                self.hang_left -= 1
            else:
                if self.rec_out is not None:
                    self.rec_out.append(np.zeros(HOP, np.float32))     # keep the timeline: silence where nothing was forwarded
                continue
            # speech-gated AGC toward a steady listening level
            if self.agc > 0 and speech:
                self.est = r_y if self.est == 0 else 0.95 * self.est + 0.05 * r_y
                want = float(np.clip(self.agc / max(self.est, 1e-4), 0.5, 4.0))
                self.agc_gain += float(np.clip(want - self.agc_gain, -0.02, 0.02)) * self.agc_gain
            y = np.clip(y * self.agc_gain, -0.98, 0.98).astype(np.float32)
            if self.rec_out is not None:
                self.rec_out.append(y.copy())
            self.passed += 1
            out.append(y)
        return out

    def stats_line(self):
        if not self.blocks:
            return None
        li = db(np.sqrt(self.sum_in / self.blocks))
        lo = db(np.sqrt(self.sum_out / self.blocks))
        clip = 100.0 * self.clipped / max(1, self.total)
        fwd = 100.0 * self.passed / self.blocks
        t = np.array(self.core.times) * 1000 if getattr(self.core, "times", None) else None
        extra = f", model {np.median(t):.2f} ms/frame" if t is not None else ""
        if t is not None:
            self.core.times.clear()
        warn = ""
        if clip > 1.0:
            warn = "   <-- INPUT CLIPPING: raise MIC_SHIFT by 1 in config.h"
        elif li < -50 and fwd > 0:
            warn = "   <-- input very quiet: lower MIC_SHIFT by 1"
        s = (f"node {self.name}: {self.rx_pkts} pkts, lost {self.lost}, level in {li:.0f} dB -> out {lo:.0f} dB, "
             f"input clipping {clip:.2f}%, forwarded {fwd:.0f}%, in-gain x{self.in_gain:.2f}, agc x{self.agc_gain:.1f}{extra}{warn}")
        self.reset_stats()
        return s

    def save(self, folder):
        from scipy.io import wavfile
        folder.mkdir(exist_ok=True)
        for tag, data in (("received_raw", self.rec_raw), ("enhanced_nogate", self.rec_enh), ("enhanced_out", self.rec_out)):
            if data:
                x = (np.clip(np.concatenate(data), -1, 1) * 32767).astype(np.int16)
                p = folder / f"node{self.name}_{tag}.wav"
                wavfile.write(str(p), 16000, x)
                print("saved", p)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--ip-a", default="192.168.4.1")
    ap.add_argument("--ip-b", default="192.168.4.50")
    ap.add_argument("--mix", type=float, default=0.1, help="post-filter: share of original signal mixed back")
    ap.add_argument("--gain", type=float, default=1.0, help="post-filter gain (AGC does the levelling; 3.0 clips)")
    ap.add_argument("--gate", type=float, default=0.01, help="speech gate: min RMS of enhanced block (0..1) to forward (0 = off)")
    ap.add_argument("--hang", type=int, default=20, help="gate hangover in blocks of 16 ms")
    ap.add_argument("--agc", type=float, default=0.10, help="target speech RMS after AGC (0 = off, 0.10 = about -20 dB)")
    ap.add_argument("--in-target", type=float, default=0.08, help="level the model input is normalised to (0 = off)")
    ap.add_argument("--margin", type=float, default=3.0, help="speech must be this many times above the steady background floor (3 = +10 dB). Raise if noise still gets through")
    ap.add_argument("--engine", choices=["sanket", "dfn"], default="sanket", help="dfn = DeepFilterNet (pip install deepfilternet), about 0.75 s delay")
    ap.add_argument("--floor-hold", type=float, default=0.5, help="seconds one talker keeps the floor (other node's audio is dropped meanwhile)")
    ap.add_argument("--record", action="store_true", help="save relay_rec/node*_received_raw.wav and *_enhanced_out.wav")
    ap.add_argument("--stub", action="store_true", help="no neural model (identity) - test only")
    ap.add_argument("--serial", default=None, help="COM port of an ESP32 that should send detected keywords over LoRa")
    ap.add_argument("--kw-thresh", type=float, default=0.85, help="keyword confidence needed (it must also be heard twice in a row)")
    ap.add_argument("--kw-cooldown", type=float, default=3.0, help="seconds before another keyword can be sent")
    ap.add_argument("--kw-source", choices=["enhanced", "raw"], default="enhanced", help="enhanced = original behaviour (default)")
    ap.add_argument("--kw-confirm", type=int, default=1, help="detections in a row needed (1 = original behaviour)")
    ap.add_argument("--serial-node", default="A", choices=["A", "B"], help="whose voice is checked for keywords")
    ap.add_argument("--seconds", type=float, default=0, help="stop after N seconds (0 = run until Ctrl+C)")
    ap.add_argument("--bind", default="0.0.0.0")
    ap.add_argument("--port-in", type=int, default=PORT_TO_AI)
    ap.add_argument("--port-out", type=int, default=PORT_FROM_AI)
    ap.add_argument("--port-hello", type=int, default=PORT_HELLO)
    a = ap.parse_args()

    core_factory = IdentityCore if a.stub else Enhancer
    dfn_run = None
    if a.engine == "dfn":
        from dfn_engine import load_dfn
        print("loading DeepFilterNet (first start downloads nothing, model is inside the package) ...")
        dfn_run = load_dfn()
        a.mix, a.in_target = 0.0, 0.0          # the delayed DeepFilterNet output must not be mixed with the live signal
    nodes = {
        a.ip_a: NodeStream("A", a.ip_a, core_factory, a.mix, a.gain, a.gate, a.hang, a.agc, a.record, a.in_target, a.margin, dfn_run),
        a.ip_b: NodeStream("B", a.ip_b, core_factory, a.mix, a.gain, a.gate, a.hang, a.agc, a.record, a.in_target, a.margin, dfn_run),
    }
    other = {a.ip_a: a.ip_b, a.ip_b: a.ip_a}
    print("model:", "DeepFilterNet" if dfn_run else ("STUB (identity)" if a.stub else nodes[a.ip_a].core.path.name))
    print(f"speech gate {a.gate} (hang {a.hang}), AGC target {a.agc}, post-filter mix {a.mix} gain {a.gain}")

    kws = ser = None
    if a.serial:
        import serial as pyserial
        ser = pyserial.Serial(a.serial, 115200, timeout=0.1)
        from sanket.paths import MODELS
        if (MODELS / "kws.onnx").exists():
            from sanket.kws import KwsRuntime
            kws = KwsRuntime()
            print(f"keyword spotter active on node {a.serial_node}'s voice -> LoRa via {a.serial}; model words: MAYDAY MEDIC FIRE HELP STATUS OK CANCEL SOS")
        else:
            print("models/kws.onnx not found: keyword sending disabled")
    kw_ip = a.ip_a if a.serial_node == "A" else a.ip_b
    ring = np.zeros(16000, np.float32)
    kw_state = {"n": 0, "last": 0.0, "cand": None, "hits": 0}

    kw_source = a.kw_source
    ser_state = {"ser": ser}

    def ser_reopen():
        import serial as pyserial
        try:
            if ser_state["ser"] is not None:
                try:
                    ser_state["ser"].close()
                except Exception:
                    pass
            ser_state["ser"] = pyserial.Serial(a.serial, 115200, timeout=0.1)
            print(f"[serial] {a.serial} reconnected")
        except Exception as e:
            ser_state["ser"] = None
            print(f"[serial] {a.serial} not available ({e}); will retry. Voice relay keeps running.")

    def ser_write(b):
        try:
            ser_state["ser"].write(b)
        except Exception as e:
            print(f"[serial] write failed ({e}): keyword NOT sent. Reconnecting ...")
            ser_reopen()

    def ser_lines():
        out = []
        if ser_state["ser"] is None:
            return out
        try:
            while ser_state["ser"].in_waiting:
                line = ser_state["ser"].readline().decode(errors="ignore").strip()
                if line:
                    out.append(line)
        except Exception as e:
            print(f"[serial] connection to {a.serial} lost ({e}) - ESP32 reset or USB unplugged. Reconnecting ...")
            ser_reopen()
        return out

    def kw_step(chunk, now):
        ring[:] = np.concatenate([ring[len(chunk):], chunk])
        kw_state["n"] += 1
        if kw_state["n"] % 16 or np.sqrt(np.mean(ring ** 2)) <= 0.01:
            return
        x_in = ring if kw_source == "enhanced" else ring * (0.5 / max(float(np.max(np.abs(ring))), 1e-3))
        word, p = kws.predict(x_in)
        if word != "background" and p >= a.kw_thresh:
            if kw_state["cand"] == word:
                kw_state["hits"] += 1
            else:
                kw_state["cand"], kw_state["hits"] = word, 1
            if kw_state["hits"] >= a.kw_confirm and now - kw_state["last"] > a.kw_cooldown:
                kw_state["last"], kw_state["hits"] = now, 0
                print(f"[KEYWORD] {word.upper()} confidence {p:.2f} -> sending 'KW {word.upper()}' to {a.serial}")
                ser_write(f"KW {word.upper()}\n".encode())
        else:
            kw_state["cand"], kw_state["hits"] = None, 0

    rx = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    rx.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 1 << 20)     # DeepFilterNet works in bursts
    rx.bind((a.bind, a.port_in))
    rx.settimeout(0.2)
    tx = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)

    stop = threading.Event()

    def hello():
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        while not stop.is_set():
            for ip in nodes:
                try:
                    s.sendto(b"SKRELAY", (ip, a.port_hello))
                except OSError:
                    pass
            stop.wait(1.0)

    threading.Thread(target=hello, daemon=True).start()
    print(f"relay running: listening on UDP {a.port_in}; Node A={a.ip_a}  Node B={a.ip_b}   (Ctrl+C to stop)")
    print("waiting for the nodes: each should answer the relay's hello within a few seconds ...")
    t_end = time.time() + a.seconds if a.seconds else None
    last_stats = start = time.time()
    warned_silent = warned_nodes = False
    unknown = set()
    floor = {"holder": None, "until": 0.0}
    try:
        while not stop.is_set():
            if t_end and time.time() > t_end:
                break
            try:
                data, (src, _) = rx.recvfrom(4096)
            except socket.timeout:
                data = None
            now = time.time()
            if data:
                st = nodes.get(src)
                if st is None:
                    if src not in unknown:
                        unknown.add(src)
                        print("ignored packets from unknown address", src, "(check --ip-a / --ip-b)")
                elif data.startswith(b"SKNODE"):
                    if not st.reachable:
                        st.reachable = True
                        print(f"node {st.name} ({src}) answered the hello: network path OK, node is in AI mode")
                else:
                    try:
                        seq, x = unpack_audio(data)
                    except Exception:
                        continue
                    blocks = st.feed(seq, x, now)
                    dst = other[src]
                    # floor control: while one node is talking, the other node's (noise) audio is not forwarded
                    if blocks:
                        if floor["holder"] not in (None, src) and now < floor["until"]:
                            blocks = []
                        else:
                            floor["holder"], floor["until"] = src, now + a.floor_hold
                    for y in blocks:
                        st_out = nodes[dst]
                        tx.sendto(pack_audio(st_out.out_seq, y), (dst, a.port_out))
                        st_out.out_seq += 1
                        if kw_source == "enhanced" and kws and ser and src == kw_ip:
                            kw_step(y, now)      # original behaviour: keyword spotting on the enhanced audio
                    if kw_source == "raw" and kws and ser and src == kw_ip:
                        kw_step(x, now)
            if ser:
                if ser_state["ser"] is None and int(now) % 3 == 0 and now - kw_state.get("retry", 0) > 2:
                    kw_state["retry"] = now
                    ser_reopen()
                for line in ser_lines():
                    print("  [ESP32]", line)
            if now - last_stats > 5:
                last_stats = now
                for st in nodes.values():
                    line = st.stats_line()
                    if line:
                        print(line)
                if now - start > 12 and not warned_nodes:
                    missing = [s.name for s in nodes.values() if not s.reachable and not s.rx_pkts]
                    if missing:
                        warned_nodes = True
                        print(f"NODE {', '.join(missing)} DID NOT ANSWER: it is not on SANKET-NET, is not in AI mode, or the same NODE_ID was uploaded to both boards. "
                              "Check its Serial Monitor first line: '=== SANKET node 2 starting ==='. Test: ping 192.168.4.50")
                if not warned_silent and now - start > 15 and not any(s.rx_pkts for s in nodes.values()):
                    warned_silent = True
                    print("NO AUDIO RECEIVED YET: laptop must be on SANKET-NET, firewall rule for UDP 4212 added, "
                          "nodes must show 'AI relay' mode. Test: ping 192.168.4.1 and ping 192.168.4.50")
    except KeyboardInterrupt:
        pass
    stop.set()
    if a.record:
        for st in nodes.values():
            st.save(Path("relay_rec"))
    print("relay stopped")


if __name__ == "__main__":
    main()
