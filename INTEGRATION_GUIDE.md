# SANKET + AEGIS integration guide

Goal: one working system where two ESP32 nodes give **wireless two-way voice**, the **laptop removes the noise with your SANKET AI model**, and **LoRa + fall detection + slide switch + vibration motor + OLED** work on top of it.

Nothing in your existing project files is changed. Everything here is **new files**. Your working AEGIS sketches stay as your backup.

---

## 0. Read this first (3 things that can silently break the build)

1. **Your LoRa module.** The AEGIS report says **RA-02**. The Ra-02 is an **SX1278 at 433 MHz**. Your SANKET status file said SX1276 at 865–867 MHz. Look at the print on your module. `config.h` is set for Ra-02 (`LORA_IS_SX1278 1`, `LORA_FREQ_MHZ 433.0`). If you really have an SX1276 / 868-915 MHz module, change those two lines. Both boards must use the same values.
2. **Your pins.** `config.h` uses the SANKET pin map (table in section 3). If your tested AEGIS sketches use different pins, change the `PIN_...` lines in `config.h` only. Do not change anything else.
3. **Parts you may not have.** The AEGIS report says "no vibration motor". If you did not fit it, set `HAS_VIBRATION 0`. If you have no slide switch, set `HAS_SWITCH 0`. The OLED (0x3C) and MPU6050 (0x68) are detected automatically. If they are missing the firmware skips them.

---

## 1. What you are building

```
 NODE A (Wi-Fi access point 192.168.4.1)            NODE B (Wi-Fi client 192.168.4.50)
 INMP441 mic, MAX98357A+speaker                      INMP441 mic, MAX98357A+speaker
 SX1278 LoRa, OLED, MPU6050, switch, motor          SX1278 LoRa, OLED, (MPU6050), switch, motor
        |                                                  |
        +------ Wi-Fi UDP voice (DIRECT, always works) ----+
        |                                                  |
        +---------> LAPTOP  relay.py (AI noise removal) <--+      AI mode: used automatically
                    SANKET model + post-filter                      while relay.py is running
        |                                                  |
        +------- LoRa (AES-128-GCM codes + text, ACK) -----+      emergencies, fall, switch
```

- **DIRECT mode:** node to node, no laptop, raw microphone audio. This is the fallback.
- **AI mode:** starts automatically when `relay.py` is running on the laptop (the nodes see its "hello" every second). Voice goes node → laptop → AI → other node. If the laptop stops, the nodes return to DIRECT mode within 3 seconds.
- **Voice is automatic half-duplex.** A node transmits only while you speak and only when it is not receiving. This stops the speaker/microphone squeal. Two people talking at the same time is not possible. Real full-duplex needs echo cancellation, which is not built.
- **LoRa never carries voice**, only 24-byte emergency codes and short text (up to 40 characters).
- **Safety logic**
  - Slide switch to SOS sends an encrypted SOS (repeated every 20 s while it stays on SOS). Back to SAFE sends CANCEL.
  - A confirmed fall starts a 10 s countdown with pulses and a beep. **Any flip of the slide switch cancels it.** If it is not cancelled, FALL is sent by LoRa.
  - The receiving node vibrates, beeps through the speaker and shows the alert on the OLED.

---

## 2. Files

Unzip `sanket_integration_pack.zip` **into your project folder (the one that contains `demo_live.py`)**.

```
sanket\                          <- your project folder
  INTEGRATION_GUIDE.md           NEW (this document)
  relay.py                       NEW  laptop AI relay
  make_secrets.py                NEW  creates secrets.h (AES key + Wi-Fi password)
  check_vectors.py               NEW  compares LoRa packets ESP32 <-> Python
  test_relay_loopback.py         NEW  tests relay without hardware
  firmware\
    sanket_aegis_node\           <- open THIS folder in Arduino IDE
      sanket_aegis_node.ino      NEW  main firmware (same file for both boards)
      config.h                   NEW  the only file you edit (NODE_ID, pins, options)
      sanket_packets.h           NEW  encrypted packet layer
      secrets.h                  NEW  placeholder; make_secrets.py overwrites it
    host_test\packet_test.cpp    NEW  PC-only test (optional, ignore it)
  (all your existing files are untouched: demo_live.py, sanket\*.py, models\, keys\ ...)
```

---

## 3. Pin map (same on both boards, defined in `config.h`)

This matches the wiring that already worked in your AEGIS firmware: the microphone and the speaker amp each have **their own I2S clock lines**.

| GPIO | Use | GPIO | Use |
|---|---|---|---|
| 5 | LoRa NSS | 26 | INMP441 SCK (mic BCLK) |
| 18 | LoRa SCK | 25 | INMP441 WS |
| 19 | LoRa MISO | 33 | INMP441 SD (mic data in) |
| 23 | LoRa MOSI | 13 | MAX98357A BCLK |
| 14 | LoRa RST | 4 | MAX98357A LRC |
| 27 | LoRa DIO0 | 32 | MAX98357A DIN |
| 21 | I2C SDA (OLED + MPU6050) | 22 | I2C SCL (OLED + MPU6050) |
| 16 | vibration motor transistor (1 kΩ to base) | 34 | slide switch middle terminal (outer: GND = SOS, 3V3 = SAFE) |

**Wire the slide switch to GPIO 34 and the motor transistor to GPIO 16** (GPIO 13 and 4 now belong to the speaker). If you ever wire the amp to the shared mic clocks instead, set `SEPARATE_SPEAKER_CLOCKS 0` in `config.h`.

INMP441: VDD→3V3, GND→GND. Your boards deliver the microphone data in the RIGHT I2S slot (`MIC_SLOT 1` in the sketch); if you wire L/R to GND use `MIC_SLOT 0`. MPU6050: AD0→GND. MAX98357A: VIN→ESP32 VIN (5 V), GND, GAIN and SD unconnected. Speaker only across the amp's two output terminals, never to GND. LoRa module: **antenna connected before power**.

---

## 4. Install once (Windows)

### 4.1 Arduino IDE
1. Arduino IDE 2.x.
2. **File → Preferences → Additional boards manager URLs:** `https://espressif.github.io/arduino-esp32/package_esp32_index.json`
3. **Tools → Board → Boards Manager →** search `esp32` → install **esp32 by Espressif Systems, version 2.0.17** (recommended; newer 3.x should also work but I have not tested it).
4. **Tools → Board → ESP32 Arduino → ESP32 Dev Module.** Upload speed 115200 if uploads are unreliable.

### 4.2 Libraries (Sketch → Include Library → Manage Libraries)
| Library | Version |
|---|---|
| **RadioLib** | **6.6.0** (not 7.x / 8.x: that is what caused your `SX1276::begin` error) |
| Adafruit SSD1306 | latest (also installs Adafruit GFX and BusIO; accept "install all") |
| Adafruit GFX Library | latest |

If RadioLib 8.x is installed: close the IDE, delete `C:\Users\smile\OneDrive\Documents\Arduino\libraries\RadioLib`, reopen, install **6.6.0** from the Library Manager.

### 4.3 Python (PowerShell, in your project folder)
```powershell
cd $HOME\Downloads\sanket\sanket
.\venv\Scripts\activate
pip install pyserial
```
(`onnxruntime`, `numpy`, `scipy`, `cryptography` are already installed.)

---

## 5. Step-by-step

### Step 1: back up
```powershell
cd $HOME\Downloads
Copy-Item -Recurse sanket sanket_backup_before_integration
```

### Step 2: unzip the pack into the project folder, then make the secrets
```powershell
cd $HOME\Downloads\sanket\sanket
.\venv\Scripts\activate
python make_secrets.py
```
It prints the Wi-Fi password and writes `firmware\sanket_aegis_node\secrets.h` from your existing `keys\psk.hex`. Both boards use this same file.

### Step 3: check the Python side
```powershell
python check_vectors.py
python test_relay_loopback.py
```
`check_vectors.py` prints four hex lines (used in step 5). `test_relay_loopback.py` must end with `RESULT: ALL PASS`. Use `python test_relay_loopback.py --stub` if you want it to skip the AI model.

### Step 4: upload Node A
1. Arduino IDE → **File → Open** → `firmware\sanket_aegis_node\sanket_aegis_node.ino`.
2. In `config.h`: `#define NODE_ID 1`. Check the LoRa lines (section 0).
3. Select the board and COM port → **Upload**.
4. **Tools → Serial Monitor**, 115200 baud, line ending **Newline**.

Expected at boot:
```
=== SANKET node 1 starting ===
[MPU6050] ready (fall detection ON)
[LoRa] ready  433.0 MHz  SF9  BW125  CR4/5  10 dBm
[WiFi] access point SANKET-NET  IP 192.168.4.1
[Voice] I2S started ...
```

### Step 5: upload Node B
Change `#define NODE_ID 2`, select the **second** COM port, upload. (If you only have one USB cable: unplug A, plug B, change NODE_ID, upload.) Expected: `[WiFi] connecting...`, then `[Link] Wi-Fi link LOST -> GOOD` within a few seconds on both boards.

### Step 6: tests (do them in this order and do not skip ahead)

Type these in the Serial Monitor.

| # | Test | Type | Expected |
|---|---|---|---|
| 1 | Crypto matches Python | `SELFTEST` on a board | 4 hex lines **identical** to `python check_vectors.py` |
| 2 | Hardware found | `STATUS` | `LoRa: ready`, `OLED ok`, `MPU6050 ok` (Node A), Wi-Fi link GOOD |
| 3 | LoRa A → B | on A: `SEND HELP` | A: `DELIVERED + ACK attempts=1`. B: `[LoRa RX] HELP from node 1`, B vibrates, beeps, OLED shows HELP |
| 4 | LoRa B → A | on B: `SEND OK` | same in the other direction |
| 5 | Free text | on A: `TEXT hello from A` | B's Serial and OLED show the text |
| 6 | Round trip | `PING` | `[PING] reply round trip ~500-800 ms` |
| 7 | Replay protection | (automatic) | repeated old packets show `REPLAY rejected` |
| 8 | Speaker, vibration, mic | a short beep at boot. Then `TONE`, `VIB`, `MIC` | speaker beeps / motor buzzes 3 times / `MIC` prints about 10 levels: low when quiet, above `VAD_THRESHOLD` when you speak |
| 9 | Slide switch | move to SOS | other node gets SOS (alarm + vibration). Back to SAFE → CANCEL |
| 10 | Fall countdown | `FALLTEST` | OLED "FALL! FLIP SWITCH". Flip the switch → cancelled. Run again and wait 10 s → other node shows FALL |
| 11 | Real fall | put the MPU6050 board in a padded box, drop it ~30 cm, leave it still | countdown starts after 2 s of stillness. Tune `FALL_...` in `config.h` if needed |
| 12 | Direct voice | speak near the mic of A (relay.py NOT running) | B's speaker plays it. Keep the boards in different rooms or at least 3 m apart, otherwise the speaker and mic squeal |
| 13 | Mic level | `STATUS` while talking | `mic level RMS` should be well above `VAD_THRESHOLD` while you speak, below it when silent |

### Step 7: AI mode (laptop relay)
1. **Join the laptop's Wi-Fi to `SANKET-NET`** (password from `make_secrets.py`, also stored in `keys\wifi_password.txt`). The laptop loses internet while connected.
2. Check you can reach both nodes:
   ```powershell
   ping 192.168.4.1
   ping 192.168.4.50
   ```
3. Allow the relay through the Windows firewall (run PowerShell **as Administrator**, once):
   ```powershell
   New-NetFirewallRule -DisplayName "SANKET relay" -Direction Inbound -Protocol UDP -LocalPort 4212 -Action Allow
   ```
4. Run the relay:
   ```powershell
   cd $HOME\Downloads\sanket\sanket
   .\venv\Scripts\activate
   python relay.py
   ```
   Expected: `model: sanket_int8.onnx`, `relay running ...`. Within 3 s both boards print `[Voice] mode -> AI relay` and the OLED shows `AI-relay`.
5. Speak at A: B plays the noise-cancelled voice. Every 5 s the relay prints packet counts, lost packets, clipping % and model time per 16 ms frame.
6. Stop the relay with Ctrl+C: the boards print `[Voice] mode -> DIRECT` after about 3 s and voice keeps working without AI.

Tuning the AI voice (no firmware change needed):
```powershell
python relay.py --mix 0.1 --gain 1.5
python relay.py --mix 0.2 --gain 1.5
```
To prove the AI path works, record it: `python relay.py --record`, speak with noise near the mic, press Ctrl+C, then listen to `relay_rec\A_received_raw.wav` (what the node sent) against `relay_rec\A_enhanced_out.wav` (what the AI sent to the other node). The 5-second lines show `level in -xx dB -> out -yy dB`: when you are only making noise the out level must be clearly lower.

Keep **clipped** under about 0.1 %. Your `demo_live.py` uses gain 3.0, which clips easily.

### Step 8: spoken keyword → real LoRa (optional)
Plug Node A (or B) into the laptop by USB and note its COM port (Device Manager). **Close the Arduino Serial Monitor** (only one program can use the port).
```powershell
python relay.py --serial COM5 --serial-node A
```
Words spotted in node A's voice (MAYDAY, MEDIC, FIRE, HELP, STATUS, OK, CANCEL, SOS) are sent to that ESP32 as `SEND <WORD>` and go out by encrypted LoRa to the other node.

### Step 9: measurements for the report
| Measure | How |
|---|---|
| LoRa delivery time | the `time=... ms` in `[LoRa TX]` lines. Repeat 20 times, report average and worst |
| LoRa success rate | 20 × `SEND HELP`: count `DELIVERED` |
| LoRa range | walk away with node B, `SEND HELP` every 10 m, note RSSI and ACK |
| Wi-Fi voice packet loss | the `lost` count from `relay.py`, and `STATUS` on the nodes |
| Voice latency | clap near A, record both A's and B's speakers with a phone, compare. Expect roughly 100–200 ms |
| AI quality | record B's speaker with a phone, compare with `evaluate_audio.py` as before |
| Model speed | printed by `relay.py` (about 0.1–0.4 ms per 16 ms frame) |

---

## 6. Serial commands

`SEND <WORD>` · `TEXT <message>` · `PING` · `STATUS` · `FALLTEST` · `CANCEL` · `RESETCTR` · `SELFTEST` · `VIB` · `TONE`

`RESETCTR` is needed only if you erase one board's memory completely (Tools → Erase All Flash). That board's counters restart from zero, so the other board rejects its messages as replays until you run `RESETCTR` on the other board.

---

## 7. Troubleshooting

| Problem | What to do |
|---|---|
| `Failed to connect to ESP32: No serial data received` | This is the upload link, not your code. Use a **data** USB cable. Select the right COM port. Install the CP210x or CH340 driver. When the IDE shows `Connecting......` **hold the BOOT button** until writing starts. Set upload speed to 115200. Unplug the LoRa NSS wire (GPIO5) and any wire on GPIO 0, 2, 12, 15 during upload. Try another USB port. A 10 µF capacitor from EN to GND also fixes some boards |
| Compile error `no matching function for call to SX1276::begin` | RadioLib is 7.x/8.x. Install **6.6.0** (section 4.2) |
| `[LoRa] init failed, code -2` | no module answers on SPI: check NSS/SCK/MISO/MOSI/RST wiring and 3V3. Code -12 or similar after that: wrong chip choice (`LORA_IS_SX1278`) |
| LoRa works one way only | both boards must use the same frequency, SF, bandwidth, sync word and `secrets.h`. Antenna on both |
| `[LoRa RX] rejected (authentication failed)` | different `secrets.h` on the two boards. Run `make_secrets.py` once, re-upload **both** |
| Node B never says GOOD | Node A must boot first. Same `WIFI_SSID` and password in `secrets.h`. 2.4 GHz only |
| No beep from the speaker | check MAX98357A BCLK→GPIO13, LRC→GPIO4, DIN→GPIO32, VIN=5 V, GND, speaker across the amp output terminals |
| Voice is silent | `MIC` and `STATUS`: if `mic level RMS` stays near 0, check INMP441 wiring (L/R→GND, SD→GPIO33, SCK→GPIO26, WS→GPIO25). Lower `MIC_SHIFT` (13) for more gain. If the mic is fine but nothing plays, check MAX98357A VIN=5 V, DIN→GPIO32, speaker on the amp output terminals |
| Voice squeals | boards too close: speaker feeds the mic. Separate them, lower `SPK_GAIN_X100`. (Half-duplex already blocks most of it) |
| Words cut off at the start | lower `VAD_THRESHOLD` (e.g. 150) |
| Constant noise sent | raise `VAD_THRESHOLD` |
| Relay shows no packets | laptop is not on `SANKET-NET`, firewall rule missing (step 7.3), or wrong `--ip-a/--ip-b`. Also test `ping 192.168.4.50` |
| Ping to Node B from the laptop fails but A works | the access point is not forwarding between stations. Tell me and I will change the design so the laptop talks to the nodes differently |
| Nodes stay in DIRECT mode with relay running | the nodes do not receive the relay's hello (UDP 4213). Check the ping above |
| Fall detection triggers too easily / never | tune `FALL_IMPACT_G`, `FALL_STILL_STD` in `config.h`. The MPU6050 must be fixed firmly to the body |

---

## 8. What is verified and what is not (say this honestly in the viva)

**Verified here (on a PC, before you got the files):**
- The encrypted packet layer compiled on a PC against mbedTLS produces **byte-identical** DATA / ACK packets to your `sanket/lora.py`, and each side opens the other's packets. The new TEXT packet follows the same rules.
- `relay.py` was tested with fake nodes: hello, forwarding A→B, block size, unknown-sender rejection. It also ran with your real ONNX model (0.12 ms per frame on the test machine).
- The firmware was syntax-checked against stand-in Arduino headers for two option sets.

**Not verified (needs your hardware):**
- Compilation with the real ESP32 core and RadioLib 6.6.0. Expect to paste back a few errors.
- I2S microphone and speaker on your wiring, the Wi-Fi access point forwarding between the laptop and Node B, real fall thresholds, real range.

**Known limits:** half-duplex voice only; raw voice in DIRECT mode is not noise-cancelled; the AI model was trained on synthetic data and its STOI is below your target; LoRa carries codes and short text only; the neural network runs on the laptop, not on the ESP32.

---

## 9. After this works

1. Battery version (18650 → TP4056 → switch → boost converter set to 5.0 V **measured before connecting**).
2. The webpage / dashboard (you said you would tell me when).
3. Retrain the model with real speech and noise data on Colab for better voice quality.
