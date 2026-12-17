"""Tests relay.py without any hardware: two fake nodes on 127.0.0.2 / 127.0.0.3 talk through the relay.

    python test_relay_loopback.py            (uses the real AI model if models/ exist, else --stub)
"""
import socket
import subprocess
import sys
import time

import numpy as np

from sanket.link import pack_audio, unpack_audio

A, B = "127.0.0.2", "127.0.0.3"
P_IN, P_OUT, P_HELLO = 24212, 24211, 24213


def node_socket(ip, port):
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.bind((ip, port))
    s.settimeout(0.5)
    return s


def main():
    stub = "--stub" in sys.argv
    cmd = [sys.executable, "relay.py", "--ip-a", A, "--ip-b", B, "--bind", "127.0.0.1",
           "--port-in", str(P_IN), "--port-out", str(P_OUT), "--port-hello", str(P_HELLO), "--seconds", "12"]
    if stub:
        cmd.append("--stub")
    relay = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    time.sleep(2.0)

    a_out = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    a_out.bind((A, 0))                       # node A sends from its own address
    b_in = node_socket(B, P_OUT)             # node B listens for enhanced audio
    b_hello = node_socket(B, P_HELLO)
    b_hello.settimeout(1.6)                  # hello is sent once per second

    # 1) hello must arrive
    try:
        hello, _ = b_hello.recvfrom(64)
        ok_hello = hello.startswith(b"SKRELAY")
    except socket.timeout:
        ok_hello = False

    # 2) node A speaks (tone + noise); node B must receive cleaned audio, block size 256
    t = np.arange(16000 * 2) / 16000
    clean = 0.3 * np.sin(2 * np.pi * 440 * t)
    noisy = (clean + 0.05 * np.random.randn(len(t))).astype(np.float32)
    sent = 0
    for i in range(0, len(noisy) - 255, 256):
        a_out.sendto(pack_audio(i // 256, noisy[i:i + 256]), ("127.0.0.1", P_IN))
        sent += 1
        time.sleep(0.004)

    got, sizes = 0, set()
    try:
        while got < sent:
            d, _ = b_in.recvfrom(4096)
            seq, x = unpack_audio(d)
            sizes.add(len(x))
            got += 1
    except socket.timeout:
        pass
    # 2b) node answers the hello; quiet noise-only audio must be dropped by the speech gate
    a_out.sendto(b"SKNODE1", ("127.0.0.1", P_IN))
    time.sleep(0.8)                                  # let the hangover from the tone expire
    b_in.settimeout(0.3)
    try:
        while True:
            b_in.recvfrom(4096)
    except socket.timeout:
        pass
    quiet = (0.0005 * np.random.randn(256 * 60)).astype(np.float32)
    for i in range(0, len(quiet) - 255, 256):
        a_out.sendto(pack_audio(1000 + i // 256, quiet[i:i + 256]), ("127.0.0.1", P_IN))
        time.sleep(0.004)
    leaked = 0
    try:
        while True:
            b_in.recvfrom(4096)
            leaked += 1
    except socket.timeout:
        pass
    # 3) a packet from an unknown address must be ignored
    u = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    u.bind(("127.0.0.9", 0))
    u.sendto(pack_audio(0, noisy[:256]), ("127.0.0.1", P_IN))
    time.sleep(0.5)
    relay.terminate()
    out = relay.communicate()[0]

    print("hello received      :", "PASS" if ok_hello else "FAIL")
    print(f"audio A -> relay -> B: sent {sent}, received {got}  ->", "PASS" if got >= sent - 2 else "FAIL")
    print("block size 256 only  :", "PASS" if sizes == {256} else f"FAIL {sizes}")
    print("node hello answer    :", "PASS" if "node A (127.0.0.2) answered the hello" in out else "FAIL")
    print(f"speech gate (20-block hangover): leaked {leaked}/60 ->", "PASS" if leaked <= 24 else "FAIL")
    print("unknown source ignored:", "PASS" if "unknown address 127.0.0.9" in out else "FAIL")
    allok = ("node A (127.0.0.2) answered the hello" in out) and leaked <= 24 and ok_hello and got >= sent - 2 and sizes == {256} and "unknown address 127.0.0.9" in out
    print("\nRESULT:", "ALL PASS" if allok else "SOMETHING FAILED\n" + out)
    sys.exit(0 if allok else 1)


if __name__ == "__main__":
    main()
