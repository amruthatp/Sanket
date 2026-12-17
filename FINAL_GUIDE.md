# SANKET + AEGIS: final update (22 Nov)

Copy these files over your project (same folders), **keep your own `secrets.h`** and `keys/`:

```
firmware/sanket_aegis_node/sanket_aegis_node.ino   (replace)
firmware/sanket_aegis_node/config.h                (replace - pin map = the one in your handover file)
relay.py  test_relay_loopback.py                   (replace)
get_datasets.py  prepare_data.py                   (new)
sanket/data.py  sanket/train.py                    (replace)
```
Replace the `.ino` **and** `config.h` together, on both boards. Only change `NODE_ID` per board (1 = A, 2 = B).
`sanket_packets.h` and `secrets.h` stay as they are.

## What was wrong and what changed
I could not see your logs, so these are causes found by reading your code, not confirmed on hardware.

| Problem | Likely cause | Fix |
|---|---|---|
| LoRa not receiving | the old code read packets only when the DIO0 pin went high. A loose or wrong DIO0 wire hides every packet | radio is now polled over SPI (no DIO0 needed), chip is checked at boot, receive mode self-heals, bad CRC / auth / replay each print a reason. New `LORATEST`, `LORARAW` |
| Fall never detected | sampling ran in the main loop and was stopped by the OLED redraw and LoRa retries; it also demanded a free-fall phase that a worn sensor rarely shows | own 200 Hz task, impact + stillness is enough (`FALL_REQUIRE_FREEFALL 0`), OLED pauses while you move. New `MPU`, `FALLLOG` |
| No fallback | none existed | Wi-Fi link not GOOD for 4 s -> `FALLBACK`: OLED shows it, a LoRa STATUS (arg 1 = WEAK, 2 = LOST) goes to the other node every 60 s, emergency codes and text keep working. Back to normal when Wi-Fi is GOOD |
| Enhanced voice poor / one-sided | Node B's mic was clipping, B's noise held the floor so A muted itself | `MIC_SHIFT 16`, automatic mic slot, relay: speech gate, one talker at a time, automatic levelling, level and clipping warnings, `--record` |

## 1. Upload (both boards)
1. Arduino IDE: board *ESP32 Dev Module*, esp32 core **2.0.17**, RadioLib **6.6.0**, upload speed 115200 (hold BOOT while "Connecting...").
2. Open `sanket_aegis_node.ino`, set `NODE_ID`, upload. Serial Monitor 115200, line ending "Newline".
3. If the speaker is wired to the **same** pins as the mic (26/25), set `SEPARATE_SPEAKER_CLOCKS 0` in `config.h`.

## 2. Test table (type in Serial Monitor; expected result)
| Command | Expect |
|---|---|
| (boot) | `[LoRa] ready chip 0x12 ...`, `[MPU6050] ready`, Node A: `[WiFi] access point` |
| `LORATEST` on A with B powered | chip 0x12, mode 5, background RSSI about -100 to -120 dBm, then `TEST PASSED`. Do it on B too |
| `SEND HELP` | `DELIVERED + ACK` on the sender, `[LoRa RX] HELP` on the other |
| `MPU` | `g` about 1.00 lying still |
| `FALLLOG` then shake the board | live g values; stop with `FALLLOG` again |
| drop-test: tap the MPU board on the table, then hold still | `impact x g` -> `POSSIBLE FALL` -> 10 s countdown on OLED; flip the switch to cancel, or wait for `FALL confirmed` and the other node shows FALL |
| `FALLTEST` | countdown without moving |
| `MIC` and speak for 3 s | `level is good` (RMS 150 or more, no clipping). Clipping: `MIC_SHIFT` 17. Quiet: 15 |
| unplug Node A power / switch the laptop off Wi-Fi for 5 s | `[Fallback] ... ACTIVE`, other node later shows `N1 WiFi LOST` |

## 3. AI voice (laptop)
```
python test_relay_loopback.py          # must end with RESULT: ALL PASS
python relay.py --record
```
Laptop on `SANKET-NET`. You should see `node A answered the hello` and `node B answered the hello` within a few seconds; OLEDs show `AI-relay`. Every 5 s each node prints level in/out, clipping %, forwarded %.
Healthy: input level -35 to -15 dB, clipping under 1 %. Listen to `relay_rec\nodeX_received_raw.wav` vs `nodeX_enhanced_out.wav`.
If `ping 192.168.4.50` from the laptop fails while `192.168.4.1` works, the ESP32 access point does not pass traffic between stations: tell me and I will switch both nodes to a Windows hotspot.
Tuning: `--mix 0.05..0.2`, `--agc 0.08..0.15`, `--gate 0.005..0.02`.

## 4. Real datasets and retraining (do it after the hardware works)
```
pip install -r requirements.txt
python get_datasets.py --sets librispeech-small,esc50,demand       # about 3.5 GB, resumable
python prepare_data.py                                             # makes data/clean and data/noise
python -m sanket.train --minutes 90 --contact-drop 1.0             # no contact mic. Add --resume to continue
python -m sanket.export_onnx
python -m sanket.evaluate
```
Back up `models` and `checkpoints` first. Kaggle (optional): `pip install kaggle`, create an API token on kaggle.com (Settings > Create New Token), put `kaggle.json` in `C:\Users\<you>\.kaggle\`, then `python get_datasets.py --kaggle chrisfilo/urbansound8k`. I could not check Kaggle slugs from here; if one fails the script says so and the rest still works. You can also add your own recordings: `python prepare_data.py --extra-speech <folder> --extra-noise <folder>`. Recording each teammate speaking through the INMP441 helps most.
Use the new model only if `evaluate` shows it is better than the old one (keep the old `models` folder to switch back).

## 5. Troubleshooting by log line
| You see | Meaning / action |
|---|---|
| `chip check FAILED: version register = 0x00` or `0xff` | SPI wiring or 3V3 power. Check NSS 5, SCK 18, MISO 19, MOSI 23, RST 14 |
| `LoRa TX radio did not finish transmitting` | antenna / power. Never run without the antenna |
| `LORATEST FAILED` and `LORARAW` on the other board shows nothing | frequency or module type differs (433 vs 868/915), or antenna missing |
| `LORARAW` shows bytes, then `authentication failed` | different `secrets.h` on the boards: run `make_secrets.py` once, upload both |
| `REPLAY rejected` | other board's memory was erased: type `RESETCTR` here |
| `bad CRC` often | interference or weak signal; move apart 1-2 m, check antennas |
| `MPU not found` | SDA 21, SCL 22, VCC 3V3. Address 0x68/0x69 are both tried |
| `Fall ignored: movement continued` | working as intended. Make the test: knock, then lie still 2 s. Too strict: raise `FALL_STILL_STD` to 0.3 or lower `FALL_IMPACT_G` to 1.8 |
| relay: `NO AUDIO RECEIVED YET` | not on SANKET-NET, firewall rule for UDP 4212, or nodes not in AI mode |

## 6. What is and is not verified
Verified here: firmware passes a syntax check against stand-in headers for five option sets; the fall detector logic on simulated signals (impact then still = alert, then walking = no alert, cancel works); relay loopback test (hello, forwarding, gate, node answer, unknown sender); data download/prepare pipeline on fake files; selftest.
Not verified: compiling with the real ESP32 core and RadioLib 6.6.0 (paste me any error), your wiring, real LoRa range, real fall thresholds, the Kaggle slug, the real download links, training with PyTorch (not installed here), and the accuracy of a model trained on the real data. Current numbers are still from synthetic data (STOI 0.761, below your 0.85 target; PESQ not measured).
