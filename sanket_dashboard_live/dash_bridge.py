"""SANKET live dashboard bridge v2.  Serves dashboard.html on http://localhost:8765 and streams live events to it.
Reads text that the nodes/relay already print.  It never writes to a COM port and never touches the audio.

  A) relay owns COM7 (normal):   python -u relay.py --engine dfn --record --serial COM7 --serial-node A | python dash_bridge.py
  B) also watch Node B on COM8:  ... | python dash_bridge.py --serial-b COM8
  C) no relay, just the boards:  python dash_bridge.py --serial-a COM7 --serial-b COM8
Never give the bridge a COM port that relay.py is already using."""
import sys, re, json, time, queue, threading, argparse, os
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler

ap = argparse.ArgumentParser()
ap.add_argument("--node", default="A", help="node on the relay's USB cable (auto-corrected from telemetry)")
ap.add_argument("--serial-a"); ap.add_argument("--serial-b"); ap.add_argument("--baud", type=int, default=115200)
ap.add_argument("--port", type=int, default=8765)
ap.add_argument("--no-stdin", action="store_true", help="do not read a pipe (use with --serial-a/--serial-b)")
a = ap.parse_args()
HERE = os.path.dirname(os.path.abspath(__file__))
subs, lock, last = [], threading.Lock(), {}
stat = {"lines": 0, "last_line": None, "sources": {}}

def emit(m):
    d = json.dumps(m)
    with lock:
        k = m["type"] + (m.get("node", "") if m["type"] == "telemetry" else "")
        if m["type"] in ("link", "rssi", "telemetry"): last[k] = d
        for q in subs: q.put(d)

nid = lambda n: "A" if str(n) == "1" else "B"
RE_KW  = re.compile(r"\[KEYWORD\]\s+(\w+)\s+confidence\s+([\d.]+)")
RE_KW2 = re.compile(r"keyword\s+(\w+)\s+\(([\d.]+)\)\s+->\s+LoRa")
RE_TX  = re.compile(r"\[LoRa TX\]\s+(\w+)\s+->\s+node\s+\d+\s*:\s*(.*?)\s+attempts=(\d+)\s+time=(\d+)")
RE_RX  = re.compile(r"\[LoRa RX\]\s+(\w+)\s+from node\s+(\d+).*?RSSI\s+(-?[\d.]+)")
RE_ST  = re.compile(r"\[LoRa RX\]\s+STATUS from node\s+(\d+):.*?link is (\w+)")
RE_LNK = re.compile(r"\[Link\] Wi-Fi link \w+ -> (GOOD|WEAK|LOST)")
etype = lambda w: w if w in ("SOS", "FALL", "STATUS", "CANCEL") else "KEYWORD"

class Src:
    def __init__(self, node): self.me = node
    def parse(self, line):
        line = re.sub(r"^\s*\[ESP32\]\s*", "", line.strip())
        if not line: return
        stat["lines"] += 1; stat["last_line"] = time.time(); stat["sources"][self.me] = time.time()
        if line.startswith("@T "):
            try: d = json.loads(line[3:])
            except ValueError: return
            nodeid = str(d.get("node_id", ""))
            if nodeid[-1:] in ("A", "B"): self.me = nodeid[-1]
            mp = d.get("mpu6050")
            emit({"type": "telemetry", "node": self.me, "wifi": d.get("wifi"), "fallback": bool(d.get("fallback")), "voice_mode": d.get("voice_mode"),
                  "lora_ok": bool(d.get("lora_ok")), "rssi": d.get("rssi") or None, "snr": d.get("snr"), "rx_good": d.get("rx_good", 0),
                  "auth_rej": d.get("auth_rejected", 0), "replay_rej": d.get("replay_rejected", 0), "tx_count": d.get("tx_count", 0),
                  "sos": bool(d.get("sos_switch")), "mic_peak": d.get("mic_peak", 0), "battery": d.get("battery_voltage"), "mpu": bool(mp), "fall": d.get("fall_state", "-")})
            return
        if (m := RE_KW.search(line)) or (m := RE_KW2.search(line)):
            emit({"type": "keyword", "word": m[1].upper(), "conf": float(m[2])}); return
        if (m := RE_LNK.search(line)): emit({"type": "link", "state": m[1]}); return
        if "REPLAY rejected" in line: emit({"type": "sec", "kind": "replay", "msg": line}); return
        if "[LoRa RX] rejected" in line: emit({"type": "sec", "kind": "forged", "msg": line}); return
        if (m := RE_ST.search(line)):
            emit({"type": "event", "node": nid(m[1]), "etype": "STATUS", "word": "WIFI " + m[2], "ms": 480}); return
        if (m := RE_TX.search(line)):
            w = m[1].upper(); ok = ("ACKNOWLEDGED" in m[2]) or ("DELIVERED" in m[2])
            emit({"type": "event", "node": self.me, "etype": etype(w), "word": w, "fail": not ok, "attempts": int(m[3]), "ms": int(m[4])}); return
        if (m := RE_RX.search(line)):
            w = m[1].upper(); emit({"type": "rssi", "dbm": float(m[3])})
            emit({"type": "event", "node": nid(m[2]), "etype": etype(w), "word": w, "ms": 480})

def pipe_reader(src):
    for raw in sys.stdin:
        sys.stdout.write(raw); sys.stdout.flush()      # the relay's console output stays visible
        try: src.parse(raw)
        except Exception as e: print("[bridge] parse error:", e)

def serial_reader(node, port):
    import serial
    src = Src(node)
    while True:
        try:
            with serial.Serial(port, a.baud, timeout=1) as s:
                print(f"[bridge] {port} open (Node {node}, read-only)", flush=True)
                while True:
                    raw = s.readline()
                    if raw: src.parse(raw.decode(errors="ignore"))
        except Exception as e:
            print(f"[bridge] {port}: {e}. Is another program (relay, Serial Monitor) using it? Retrying in 3 s", flush=True); time.sleep(3)

if not a.no_stdin and not sys.stdin.isatty(): threading.Thread(target=pipe_reader, args=(Src(a.node.upper()),), daemon=True).start()
if a.serial_a: threading.Thread(target=serial_reader, args=("A", a.serial_a), daemon=True).start()
if a.serial_b: threading.Thread(target=serial_reader, args=("B", a.serial_b), daemon=True).start()

class H(BaseHTTPRequestHandler):
    def log_message(self, *x): pass
    def do_GET(self):
        if self.path.startswith("/events"):
            self.send_response(200); self.send_header("Content-Type", "text/event-stream"); self.send_header("Cache-Control", "no-cache"); self.send_header("Access-Control-Allow-Origin", "*"); self.end_headers()
            q = queue.Queue()
            with lock:
                subs.append(q)
                for v in last.values(): q.put(v)
            try:
                while True:
                    try: self.wfile.write(("data: " + q.get(timeout=15) + "\n\n").encode())
                    except queue.Empty: self.wfile.write(b": ping\n\n")
                    self.wfile.flush()
            except Exception: pass
            finally:
                with lock:
                    if q in subs: subs.remove(q)
            return
        if self.path.startswith("/api/status"):
            b = json.dumps({**stat, "clients": len(subs)}).encode()
            self.send_response(200); self.send_header("Content-Type", "application/json"); self.send_header("Access-Control-Allow-Origin", "*"); self.end_headers(); self.wfile.write(b); return
        try: body = open(os.path.join(HERE, "dashboard.html"), "rb").read()
        except OSError: self.send_error(404, "dashboard.html must be next to dash_bridge.py"); return
        body = b"<!doctype html><html><head><meta charset=utf-8><meta name=viewport content='width=device-width,initial-scale=1'></head>" + body + b"</html>"
        self.send_response(200); self.send_header("Content-Type", "text/html; charset=utf-8"); self.send_header("Content-Length", str(len(body))); self.end_headers(); self.wfile.write(body)

print(f"[bridge] dashboard: http://localhost:{a.port}    check data flow: http://localhost:{a.port}/api/status", flush=True)
ThreadingHTTPServer(("0.0.0.0", a.port), H).serve_forever()
