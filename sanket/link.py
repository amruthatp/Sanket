"""Wi-Fi voice link: sequence-numbered UDP audio + GOOD / WEAK / LOST link manager."""
import socket
import struct
import time
from collections import deque

import numpy as np

GOOD, WEAK, LOST = "GOOD", "WEAK", "LOST"
_RANK = {LOST: 0, WEAK: 1, GOOD: 2}


class LinkManager:
    """Classifies the link from packet loss over the last `window` sequence numbers.

    loss < weak_th -> GOOD, < lost_th -> WEAK, otherwise LOST (also LOST after `silence` s without packets).
    Downgrades are immediate; upgrades need `up_count` consecutive better evaluations (hysteresis).
    """

    def __init__(self, window=100, weak_th=0.05, lost_th=0.30, silence=1.0, up_count=5):
        self.window, self.weak_th, self.lost_th = window, weak_th, lost_th
        self.silence, self.up_count = silence, up_count
        self.seen = deque(maxlen=4 * window)
        self.hi = None
        self.first = None
        self.last_rx = None
        self.state = LOST
        self._better = 0

    def on_packet(self, seq, now):
        self.seen.append(seq)
        self.hi = seq if self.hi is None else max(self.hi, seq)
        self.first = seq if self.first is None else min(self.first, seq)
        self.last_rx = now

    def loss(self):
        if self.hi is None:
            return 1.0
        lo = max(self.first, self.hi - self.window + 1)
        expected = self.hi - lo + 1
        got = len({s for s in self.seen if lo <= s <= self.hi})
        return 1.0 - got / expected

    def evaluate(self, now):
        if self.last_rx is None or now - self.last_rx > self.silence:
            raw = LOST
        else:
            l = self.loss()
            raw = GOOD if l < self.weak_th else (WEAK if l < self.lost_th else LOST)
        if _RANK[raw] < _RANK[self.state]:
            self.state, self._better = raw, 0
        elif _RANK[raw] > _RANK[self.state]:
            self._better += 1
            if self._better >= self.up_count:
                self.state, self._better = raw, 0
        else:
            self._better = 0
        return self.state

    def route(self, critical=False):
        """Flow chart of the report: critical event or link WEAK/LOST -> LoRa, else Wi-Fi voice."""
        if critical or self.state != GOOD:
            return ["lora"] + (["wifi"] if self.state != LOST else [])
        return ["wifi"]


# -------------------------------------------------------------- UDP audio
def pack_audio(seq, samples):
    pcm = np.clip(np.asarray(samples) * 32767, -32768, 32767).astype("<i2")
    return struct.pack(">IH", seq, len(pcm)) + pcm.tobytes()


def unpack_audio(data):
    seq, n = struct.unpack(">IH", data[:6])
    return seq, np.frombuffer(data[6:6 + 2 * n], dtype="<i2").astype(np.float32) / 32767


class UdpSender:
    def __init__(self, host, port):
        self.addr = (host, port)
        self.s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.seq = 0

    def send(self, samples):
        self.s.sendto(pack_audio(self.seq, samples), self.addr)
        self.seq += 1


class UdpReceiver:
    def __init__(self, port, host="0.0.0.0"):
        self.s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.s.bind((host, port))
        self.s.settimeout(0.05)
        self.link = LinkManager()
        self.last = np.zeros(256, np.float32)

    def poll(self):
        """Returns (samples, state). Lost frames are concealed with a faded copy of the last frame."""
        now = time.time()
        try:
            data, _ = self.s.recvfrom(4096)
            seq, x = unpack_audio(data)
            self.link.on_packet(seq, now)
            self.last = x
            out = x
        except socket.timeout:
            out = self.last * 0.5
            self.last = out
        return out, self.link.evaluate(now)
