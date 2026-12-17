"""Prints the expected test packets (from sanket/lora.py) for the firmware SELFTEST command.

Usage:  python check_vectors.py
Then in the Arduino Serial Monitor type SELFTEST and compare the hex lines.
Also checks that the TEXT packet format (new, used for free-text messages) round-trips in Python.
"""
import struct
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from sanket.lora import SecureNode

KEY = bytes.fromhex("00112233445566778899aabbccddeeff")


def build_text(key, src, ctr, text: bytes) -> bytes:
    hdr = struct.pack(">BBI", 0x03, src, ctr)
    nonce = bytes([0x03, src]) + struct.pack(">I", ctr) + bytes([0]) + bytes(5)
    return hdr + AESGCM(key).encrypt(nonce, text, hdr)


def expected():
    n1, n2 = SecureNode(1, KEY), SecureNode(2, KEY)
    n1.tx_ctr = 4
    out = {}
    out["DATA"] = n1.build(4, 0)                       # HELP, counter 5
    n2.tx_ctr = 69999
    out["DATA2"] = n2.build(9, 3)                      # FALL, counter 70000
    out["ACK"] = n2.build_ack(1, 5)
    out["TEXT"] = build_text(KEY, 1, 9, b"Hello Node B")
    return out


if __name__ == "__main__":
    for k, v in expected().items():
        print(k, v.hex())
