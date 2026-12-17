# SANKET live dashboard v3 (amber design)
Copy this whole folder `sanket_dashboard_live` into your sanket folder (replace the old one). Do not keep two copies.

## How it behaves now
- Start dash_bridge.py FIRST (or any time). Open http://localhost:8765  (double-clicking dashboard.html also works).
- No bridge  -> page shows DEMO DATA and says "bridge not found".
- Bridge running -> page switches to LIVE and CLEARS all dummy numbers. It says "Waiting for hardware" until a board reports.
- If it says "Bridge connected, but the boards send no telemetry lines": flash firmware_update10 (below).
- Check what the bridge receives: http://localhost:8765/api/status  ("lines": 0 = nothing arrives; check the `|` and COM ports)

## Run (close Arduino Serial Monitor first; one program per COM port)
python -u relay.py --engine dfn --record --serial COM7 --serial-node A | python sanket_dashboard_live\dash_bridge.py --serial-b COM8
Boards only (no relay):  python sanket_dashboard_live\dash_bridge.py --serial-a COM7 --serial-b COM8
Bridge alone to test the page:  python sanket_dashboard_live\dash_bridge.py --no-stdin

## Arduino change (needed for node status cards, mic level, fall state, RSSI/SNR)
Without it you still get: keyword detections, alert ACK/FAIL, link changes, LoRa RX events, security rejections.
1. Open your sketch folder (firmware\sanket_aegis_node). Make a backup copy of the folder first.
2. Replace ONLY sanket_aegis_node.ino and config.h with the ones in firmware_update10. KEEP your own node_id.h and secrets.h.
3. Arduino IDE: Board = ESP32 Dev Module, ESP32 core 2.0.17, RadioLib 6.6.0.
4. Set node_id.h: NODE_ID 1 for Node A, NODE_ID 2 for Node B. Upload to each board (one USB cable at a time).
5. Serial Monitor 115200: every 2 s a line starting with  @T {"node_id":...  must appear. Close the monitor afterwards.
