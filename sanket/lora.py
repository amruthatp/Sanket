"""Secure LoRa emergency link (simulation of the node logic that will run on the ESP32).

* AES-128-GCM authenticated encryption, header authenticated as AAD
* nonce = type | node id | 32-bit counter | zeros  (unique per key, never reused for new data)
* persistent, monotonically increasing TX counter; per-source replay rejection
* authenticated ACKs, bounded retransmission (4 attempts), duplicate-safe re-ACK
* SX1276 airtime model + rolling 1 % duty-cycle budget
"""
import json
import math
import struct
from pathlib import Path

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

DATA, ACK = 0x01, 0x02
CODES = {"MAYDAY": 1, "MEDIC": 2, "FIRE": 3, "HELP": 4, "STATUS": 5, "OK": 6, "CANCEL": 7, "SOS": 8, "FALL": 9}
CODE_NAMES = {v: k for k, v in CODES.items()}
DATA_HDR = 6      # type, src, counter(4)
ACK_HDR = 7       # type, acker, acked_src, counter(4)
TAG = 16


class AuthError(Exception):
    pass


class ReplayError(Exception):
    pass


def airtime(payload_bytes, sf=9, bw=125e3, cr=1, preamble=8, crc=True, explicit_header=True):
    """LoRa time-on-air in seconds (Semtech SX127x formula, CR=1 means 4/5)."""
    tsym = (2 ** sf) / bw
    de = 1 if (sf >= 11 and bw == 125e3) else 0
    ih = 0 if explicit_header else 1
    num = 8 * payload_bytes - 4 * sf + 28 + 16 * (1 if crc else 0) - 20 * ih
    n_pay = 8 + max(math.ceil(num / (4 * (sf - 2 * de))) * (cr + 4), 0)
    return (preamble + 4.25) * tsym + n_pay * tsym


class DutyCycle:
    """Rolling-window airtime budget (default 1 % of 3600 s)."""

    def __init__(self, limit=0.01, window=3600.0):
        self.limit, self.window, self.log = limit, window, []   # log of (start, airtime)

    def used(self, t):
        return sum(a for s, a in self.log if s > t - self.window)

    def wait_until_allowed(self, t, at):
        budget = self.limit * self.window
        while self.used(t) + at > budget:
            live = [s for s, _ in self.log if s > t - self.window]
            t = min(live) + self.window + 1e-6          # wait for the oldest burst to expire
        return t

    def record(self, t, at):
        self.log.append((t, at))
        self.log = [(s, a) for s, a in self.log if s > t - self.window]


class SecureNode:
    def __init__(self, node_id, key, counter_file=None):
        if len(key) != 16:
            raise ValueError("AES-128 key must be 16 bytes")
        self.id = node_id
        self.aes = AESGCM(key)
        self.counter_file = Path(counter_file) if counter_file else None
        self.tx_ctr = 0
        if self.counter_file and self.counter_file.exists():
            self.tx_ctr = int(json.loads(self.counter_file.read_text())["tx"])
        self.rx_last = {}

    def _save(self):
        if self.counter_file:
            self.counter_file.write_text(json.dumps({"tx": self.tx_ctr}))

    @staticmethod
    def _nonce(ptype, src, ctr, extra=0):
        return bytes([ptype, src]) + struct.pack(">I", ctr) + bytes([extra]) + bytes(5)

    def build(self, code, arg=0):
        self.tx_ctr += 1
        if self.tx_ctr > 0xFFFFFFFF:
            raise OverflowError("counter exhausted - provision a new key")
        self._save()
        hdr = struct.pack(">BBI", DATA, self.id, self.tx_ctr)
        ct = self.aes.encrypt(self._nonce(DATA, self.id, self.tx_ctr), bytes([code, arg]), hdr)
        return hdr + ct

    def build_ack(self, acked_src, ctr):
        hdr = struct.pack(">BBBI", ACK, self.id, acked_src, ctr)
        return hdr + self.aes.encrypt(self._nonce(ACK, self.id, ctr, acked_src), b"", hdr)

    def open(self, pkt):
        if len(pkt) < 1 + TAG:
            raise AuthError("too short")
        try:
            if pkt[0] == DATA:
                hdr, body = pkt[:DATA_HDR], pkt[DATA_HDR:]
                _, src, ctr = struct.unpack(">BBI", hdr)
                pt = self.aes.decrypt(self._nonce(DATA, src, ctr), body, hdr)
            elif pkt[0] == ACK:
                hdr, body = pkt[:ACK_HDR], pkt[ACK_HDR:]
                _, src, acked, ctr = struct.unpack(">BBBI", hdr)
                pt = self.aes.decrypt(self._nonce(ACK, src, ctr, acked), body, hdr)
            else:
                raise AuthError("unknown type")
        except (InvalidTag, struct.error):
            raise AuthError("authentication failed")
        if pkt[0] == ACK:
            return dict(type="ack", src=src, acked=acked, ctr=ctr)
        last = self.rx_last.get(src, 0)
        if ctr < last:
            raise ReplayError(f"replay: ctr {ctr} < {last}")
        dup = ctr == last
        self.rx_last[src] = max(last, ctr)
        return dict(type="data", src=src, ctr=ctr, code=pt[0], arg=pt[1],
                    name=CODE_NAMES.get(pt[0], "?"), duplicate=dup)


class LoraChannel:
    """Lossy channel: drops packets with probability `loss`, optionally flips a bit."""

    def __init__(self, loss=0.0, rng=None, corrupt=0.0):
        import random
        self.loss, self.corrupt, self.rng = loss, corrupt, rng or random.Random(0)

    def transmit(self, pkt):
        if self.rng.random() < self.loss:
            return None
        if self.rng.random() < self.corrupt:
            b = bytearray(pkt)
            b[self.rng.randrange(len(b))] ^= 1 << self.rng.randrange(8)
            return bytes(b)
        return pkt


def send_reliable(tx, rx, code, arg=0, uplink=None, downlink=None, duty=None, t0=0.0,
                  max_attempts=4, ack_timeout=0.4, sf=9):
    """Send one emergency code with ACK + bounded retransmission (virtual-time simulation).

    The SAME packet (same counter) is retransmitted, so the receiver can recognise duplicates.
    Returns dict(delivered, acked, attempts, elapsed, airtime).
    """
    uplink = uplink or LoraChannel()
    downlink = downlink or LoraChannel()
    duty = duty or DutyCycle()
    pkt = tx.build(code, arg)
    at, ack_at = airtime(len(pkt), sf), airtime(ACK_HDR + TAG, sf)
    t, delivered, used = t0, False, 0.0
    for k in range(1, max_attempts + 1):
        t = duty.wait_until_allowed(t, at)
        duty.record(t, at)
        t += at
        used += at
        got = uplink.transmit(pkt)
        acked = False
        if got is not None:
            try:
                info = rx.open(got)
                if info["type"] == "data":
                    if not info["duplicate"]:
                        delivered = True
                    ack = downlink.transmit(rx.build_ack(info["src"], info["ctr"]))
                    t += ack_at
                    if ack is not None:
                        a = tx.open(ack)
                        acked = a["type"] == "ack" and a["acked"] == tx.id and a["ctr"] == tx.tx_ctr
            except (AuthError, ReplayError):
                pass
        if acked:
            return dict(delivered=True, acked=True, attempts=k, elapsed=t - t0, airtime=used)
        t += ack_timeout
    return dict(delivered=delivered, acked=False, attempts=max_attempts, elapsed=t - t0, airtime=used)


def load_or_create_key(path):
    import os
    p = Path(path)
    if p.exists():
        return bytes.fromhex(p.read_text().strip())
    k = os.urandom(16)
    p.write_text(k.hex())
    return k
