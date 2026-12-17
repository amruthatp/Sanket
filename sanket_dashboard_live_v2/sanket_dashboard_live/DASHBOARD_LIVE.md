# SANKET live dashboard v2 (the amber design) - http://localhost:8765
Files: dash_bridge.py + dashboard.html (keep them together; put the folder anywhere, e.g. next to relay.py).
Firmware: copy firmware_update10\sanket_aegis_node.ino and config.h over your sketch (keep YOUR node_id.h and secrets.h), flash BOTH boards.
It adds a status line every 2 s that the dashboard reads (Wi-Fi state, LoRa chip ok, mic level, switch, fall state, RSSI/SNR). No pin changes.
NODE_ID must be 1 on Node A and 2 on Node B.

RUN (close Arduino Serial Monitor first; one program per COM port):
 1) Relay on Node A + dashboard:
    python -u relay.py --engine dfn --record --serial COM7 --serial-node A | python sanket_dashboard_live\dash_bridge.py
 2) Same, and also watch Node B on COM8 (relay does not use COM8):
    python -u relay.py --engine dfn --record --serial COM7 --serial-node A | python sanket_dashboard_live\dash_bridge.py --serial-b COM8
 3) Boards only, no relay:
    python sanket_dashboard_live\dash_bridge.py --serial-a COM7 --serial-b COM8
Open http://localhost:8765 . Top bar must say "LIVE · relay connected".
Not working? Open http://localhost:8765/api/status : "lines": 0 means nothing is reaching the bridge (check the pipe `|` and the COM ports).
The bridge only READS text. It never writes to a port and never touches audio, so noise cancellation is unaffected.
Needs only Python (no pip installs) when using the pipe; --serial-a/--serial-b need `python -m pip install pyserial` (relay already has it).
Live: node cards (Wi-Fi, LoRa chip, fall sensor, battery if fitted), link health, alerts + ACK/FAIL + time, keywords, RSSI/SNR, security counters, mic level drives the waveform.
Still illustrative: heartbeat bar and waveform shape. Battery shows "not measured" until a divider is wired and HAS_VBAT is set to 1.
