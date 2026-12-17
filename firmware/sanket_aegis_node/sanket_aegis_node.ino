/*
  SANKET / AEGIS integrated node firmware  (ESP32-WROOM-32 DevKit)

  Wi-Fi voice : INMP441 mic -> UDP -> other node (DIRECT) or laptop AI relay (AI) -> MAX98357A speaker
  LoRa        : AES-128-GCM codes + free text, ACK, 4 retries, replay protection (sanket/lora.py compatible)
  Safety      : MPU6050 fall detection, slide switch (SOS / SAFE), vibration motor, OLED status

  Libraries : RadioLib 6.6.0 (NOT 7.x/8.x), Adafruit SSD1306, Adafruit GFX.  Board package: esp32 by Espressif 2.0.17 (recommended).
  Edit config.h only.  Run make_secrets.py on the laptop first.

  v3 changes: LoRa receive/transmit no longer depend on the DIO0 wire (radio is polled over SPI, self-heals, chip is
  checked at boot); fall detection runs in its own 200 Hz task and no longer needs a free-fall phase; Wi-Fi -> LoRa
  FALLBACK mode; automatic microphone slot; new commands MIC, MPU, FALLLOG, LORATEST, LORARAW, LINK.
*/

#include <Arduino.h>
#include <Wire.h>
#include <SPI.h>
#include <WiFi.h>
#include <WiFiUdp.h>
#include <Preferences.h>
#include <RadioLib.h>
#include <Adafruit_GFX.h>
#include <Adafruit_SSD1306.h>
#include "driver/i2s.h"

#include "config.h"
#include "secrets.h"
#include "sanket_packets.h"

#define PEER_ID ((NODE_ID) == 1 ? 2 : 1)

// ------------------------------------------------------------------ globals
SkCrypto sk;
Preferences prefs;
Adafruit_SSD1306 oled(128, 64, &Wire, -1);
bool oledOk = false, mpuOk = false, loraOk = false;
SemaphoreHandle_t i2cMtx = nullptr;           // OLED (loop) and MPU6050 (fall task) share the I2C bus
volatile bool fallCancelReq = false, fallForceReq = false, fallAlertPending = false, fallLog = false;
volatile uint32_t lastMotionMs = 0, mpuSamples = 0, mpuFails = 0;
volatile float fallG = 1.0f;
bool loraRawLog = false;
uint32_t lastLoraRxMs = 0;
uint32_t loraCrcErr = 0, loraHeals = 0, loraRawRx = 0, loraTxFail = 0;
bool fallbackActive = false;

#if LORA_IS_SX1278
SX1278 radio = new Module(PIN_LORA_NSS, PIN_LORA_DIO0, PIN_LORA_RST, RADIOLIB_NC);
#else
SX1276 radio = new Module(PIN_LORA_NSS, PIN_LORA_DIO0, PIN_LORA_RST, RADIOLIB_NC);
#endif

uint32_t txCtr = 0;
uint32_t rxLast[3] = {0, 0, 0};     // last accepted counter per source node (index = node id)
volatile bool ackSeen = false;
volatile uint8_t ackFrom = 0;
volatile uint32_t ackCtr = 0;
uint32_t replayRejected = 0, authRejected = 0, loraRxGood = 0, loraTxCount = 0;
float lastRssi = 0, lastSnr = 0;

char lastLora[32] = "none yet";
char lastText[SK_MAX_TEXT + 1] = "";
uint32_t peerAlertMs = 0, peerFbMs = 0; uint8_t peerFb = 0;   // peerFb: 0 none, 1 peer Wi-Fi WEAK, 2 peer Wi-Fi LOST (it is in LoRa fallback)
uint8_t peerAlertCode = 0;

// duty-cycle log
struct DutyEntry { uint32_t start; uint32_t ms; };
DutyEntry dutyLog[48];
uint8_t dutyN = 0;

// Wi-Fi / link
WiFiUDP udpVoice, udpAI, udpHello, udpHb, udpAlert;
IPAddress ipA(IP_A), ipB(IP_B);
IPAddress ipPeer = (NODE_ID == 1) ? ipB : ipA;
volatile uint32_t laptopIpRaw = 0;   // learned from the relay "hello"
volatile uint32_t lastHelloMs = 0;
volatile uint32_t lastVoiceRxMs = 0; // last time voice audio arrived
volatile uint32_t lastVoiceTxMs = 0; // last time we sent voice
volatile bool aiMode = false;
volatile uint32_t voicePktsRx = 0, voicePktsTx = 0, voiceUnderruns = 0;
volatile float micRmsNow = 0;

// link monitor from heartbeats
uint32_t hbSeq = 0, hbExpected = 0, hbLastMs = 0;
uint8_t hbHist[20];                 // 1 = received, 0 = missed (ring)
uint32_t hbHistN = 0;
const char* linkState = "LOST";

// tone request for the speaker (used for alerts)
volatile uint16_t toneFreq = 0;
volatile uint32_t toneUntilMs = 0;

// vibration pattern engine
uint8_t vibBursts = 0; uint32_t vibNext = 0; bool vibOn = false; uint16_t vibOnMs = 150, vibOffMs = 150;

// ------------------------------------------------------------------ small helpers
static inline uint32_t nowMs() { return millis(); }

void vibrate(uint8_t bursts, uint16_t onMs = 150, uint16_t offMs = 150) {
#if HAS_VIBRATION
  vibBursts = bursts; vibOnMs = onMs; vibOffMs = offMs; vibNext = nowMs(); vibOn = false;
#endif
}

void vibrateTick() {
#if HAS_VIBRATION
  if (vibBursts == 0 && !vibOn) return;
  if ((int32_t)(nowMs() - vibNext) < 0) return;
  if (!vibOn) { digitalWrite(PIN_MOTOR, HIGH); vibOn = true; vibNext = nowMs() + vibOnMs; }
  else { digitalWrite(PIN_MOTOR, LOW); vibOn = false; if (vibBursts) vibBursts--; vibNext = nowMs() + vibOffMs; }
#endif
}

void playTone(uint16_t hz, uint16_t ms) {
#if HAS_VOICE
  toneFreq = hz; toneUntilMs = nowMs() + ms;
#endif
}

void alertTones(uint8_t code) {
  if (skIsCritical(code)) { playTone(1800, 700); }
  else playTone(1000, 200);
}

// ------------------------------------------------------------------ duty cycle
uint32_t dutyUsedMs() {
  uint32_t t = nowMs(), used = 0;
  for (uint8_t i = 0; i < dutyN; i++) if (t - dutyLog[i].start < 3600000UL) used += dutyLog[i].ms;
  return used;
}
void dutyRecord(uint32_t ms) {
  uint32_t t = nowMs();
  uint8_t k = 0;
  for (uint8_t i = 0; i < dutyN; i++) if (t - dutyLog[i].start < 3600000UL) dutyLog[k++] = dutyLog[i];
  dutyN = k;
  if (dutyN < 48) dutyLog[dutyN++] = {t, ms};
}
bool dutyAllows(uint32_t ms, bool critical) {
#if DUTY_ENFORCE
  if (critical) return true;
  return dutyUsedMs() + ms <= (uint32_t)(3600000.0 * DUTY_LIMIT_PERCENT / 100.0);
#else
  return true;
#endif
}

// ------------------------------------------------------------------ LoRa
// Direct SPI register access (same SPI bus RadioLib uses; everything runs in the main loop, never in a task).
// This makes receive and transmit independent of the DIO0 wire, so a loose/wrong DIO0 can no longer hide packets.
#define REG_OPMODE   0x01
#define REG_IRQFLAGS 0x12
#define REG_RSSI     0x1B
#define REG_VERSION  0x42
static uint8_t loraRegRead(uint8_t r) {
  SPI.beginTransaction(SPISettings(1000000, MSBFIRST, SPI_MODE0));
  digitalWrite(PIN_LORA_NSS, LOW);
  SPI.transfer(r & 0x7F);
  uint8_t v = SPI.transfer(0);
  digitalWrite(PIN_LORA_NSS, HIGH);
  SPI.endTransaction();
  return v;
}
static void loraRegWrite(uint8_t r, uint8_t v) {
  SPI.beginTransaction(SPISettings(1000000, MSBFIRST, SPI_MODE0));
  digitalWrite(PIN_LORA_NSS, LOW);
  SPI.transfer(r | 0x80);
  SPI.transfer(v);
  digitalWrite(PIN_LORA_NSS, HIGH);
  SPI.endTransaction();
}

void loraListen() { if (loraOk) { radio.startReceive(); loraRegWrite(REG_IRQFLAGS, 0xFF); } }

bool loraSend(const uint8_t* pkt, size_t n) {
  if (!loraOk) return false;
  uint32_t at = skAirtimeMs(n, LORA_SF);
  dutyRecord(at);
  loraRegWrite(REG_IRQFLAGS, 0xFF);
  int st = radio.startTransmit((uint8_t*)pkt, n);
  loraTxCount++;
  bool done = false;
  if (st == RADIOLIB_ERR_NONE) {
    uint32_t t0 = nowMs();
    while (nowMs() - t0 < at + 600) {                 // TX_DONE flag (0x08)
      if (loraRegRead(REG_IRQFLAGS) & 0x08) { done = true; break; }
      delay(1);
    }
  }
  if (!done) { loraTxFail++; Serial.printf("[LoRa TX] radio did not finish transmitting (status %d)\n", st); }
  loraListen();
  return done;
}

void saveRx(uint8_t src) {
  char key[6]; snprintf(key, sizeof(key), "rx%u", src);
  prefs.putUInt(key, rxLast[src]);
}

void showLast(const char* s) { strncpy(lastLora, s, sizeof(lastLora) - 1); lastLora[sizeof(lastLora) - 1] = 0; }

void onDataFromPeer(const SkInfo& in) {
  char b[32];
  if (in.type == SK_TEXT) {
    strncpy(lastText, in.text, SK_MAX_TEXT); lastText[SK_MAX_TEXT] = 0;
    snprintf(b, sizeof(b), "TXT:%s", in.text);
    showLast(b);
    Serial.printf("[LoRa RX] TEXT from node %u: %s   (RSSI %.0f dBm)\n", in.src, in.text, lastRssi);
    vibrate(1, 200, 100); playTone(1200, 150);
    return;
  }
  if (in.code == SK_STATUS) { peerFb = in.arg; peerFbMs = nowMs(); }                       // arg 0 = peer is fine again
  if (in.code == SK_STATUS && in.arg) {
    snprintf(b, sizeof(b), "N%u WiFi %s", in.src, in.arg == 1 ? "WEAK" : "LOST");
    showLast(b);
    Serial.printf("[LoRa RX] STATUS from node %u: its Wi-Fi link is %s  (it switched to LoRa fallback)  RSSI %.0f dBm\n", in.src, in.arg == 1 ? "WEAK" : "LOST", lastRssi);
    return;
  }
  snprintf(b, sizeof(b), "RX %s (N%u)", skCodeName(in.code), in.src);
  showLast(b);
  Serial.printf("[LoRa RX] %s from node %u  arg=%u  ctr=%lu  RSSI %.0f dBm\n", skCodeName(in.code), in.src, in.arg,
                (unsigned long)in.ctr, lastRssi);
  if (in.code == SK_FALL) Serial.printf("*** FALL DETECTED - NODE %s ***  (vibration + alarm tone on this node)\n", in.src == 1 ? "A" : "B");
  if (in.code == SK_CANCEL) { peerAlertMs = 0; peerAlertCode = 0; vibrate(1, 120, 80); return; }
  if (skIsCritical(in.code)) { peerAlertMs = nowMs(); peerAlertCode = in.code; vibrate(3, 300, 150); }
  else vibrate(1, 150, 100);
  alertTones(in.code);
}

// process one received LoRa packet (data -> ACK + action, ack -> flag)
void handleLoraPacket(const uint8_t* b, size_t n) {
  SkInfo in;
  if (!sk.open(b, n, in)) { authRejected++; Serial.printf("[LoRa RX] rejected: %u bytes, authentication failed (different secrets.h on the two boards, or foreign packet)\n", (unsigned)n); return; }
  loraRxGood++; lastLoraRxMs = nowMs();
  if (in.type == SK_ACK) {
    if (in.acked == NODE_ID && in.src == PEER_ID) { ackCtr = in.ctr; ackFrom = in.src; ackSeen = true; }
    return;
  }
  if (in.src != PEER_ID) return;
  uint32_t last = rxLast[in.src];
  if (in.ctr < last) { replayRejected++; Serial.printf("[LoRa RX] REPLAY rejected (ctr %lu < %lu). If the other board was re-flashed with erased memory, type RESETCTR here\n", (unsigned long)in.ctr, (unsigned long)last); return; }
  bool dup = (in.ctr == last);
  uint8_t ack[SK_ACK_HDR + SK_TAG];
  size_t an = sk.buildAck(NODE_ID, in.src, in.ctr, ack);
  delay(30 + (esp_random() & 0x1F));
  loraSend(ack, an);
  if (!dup) { rxLast[in.src] = in.ctr; saveRx(in.src); onDataFromPeer(in); }
}

// check the radio once; returns true if something was read
bool loraPoll() {
  if (!loraOk) return false;
  uint8_t irq = loraRegRead(REG_IRQFLAGS);
  if (!(irq & 0x40)) return false;                      // RX_DONE not set
  if (irq & 0x20) {                                     // payload CRC error
    loraCrcErr++; loraRegWrite(REG_IRQFLAGS, 0xFF);
    Serial.println("[LoRa RX] packet with bad CRC (noise / interference / wrong settings on the other board)");
    loraListen(); return true;
  }
  uint8_t buf[SK_MAX_PACKET + 8];
  size_t n = radio.getPacketLength();
  if (n == 0 || n > sizeof(buf)) { loraRegWrite(REG_IRQFLAGS, 0xFF); loraListen(); return true; }
  int st = radio.readData(buf, n);
  lastRssi = radio.getRSSI(); lastSnr = radio.getSNR();
  loraRegWrite(REG_IRQFLAGS, 0xFF);
  loraRawRx++;
  if (loraRawLog) {
    Serial.printf("[LoRa RAW] %u bytes  RSSI %.0f  SNR %.1f  status %d  :", (unsigned)n, lastRssi, radio.getSNR(), st);
    for (size_t i = 0; i < n && i < 16; i++) Serial.printf(" %02x", buf[i]);
    Serial.println(n > 16 ? " ..." : "");
  }
  if (st == RADIOLIB_ERR_NONE) handleLoraPacket(buf, n);
  else Serial.printf("[LoRa RX] read error %d\n", st);
  loraListen();
  return true;
}

bool loraBegin();
// every few seconds: make sure the radio chip answers and is still in receive mode
void loraHeal() {
  static uint32_t last = 0;
  if (nowMs() - last < 3000) return;
  last = nowMs();
  if (!loraOk) { loraBegin(); return; }
  uint8_t ver = loraRegRead(REG_VERSION);
  if (ver != 0x12) { Serial.printf("[LoRa] chip stopped answering (version register 0x%02x, expected 0x12) - re-initialising\n", ver); loraOk = false; loraBegin(); return; }
  uint8_t mode = loraRegRead(REG_OPMODE) & 0x07;
  if (mode != 5) { loraHeals++; Serial.printf("[LoRa] radio was not in receive mode (mode %u) - restarted receive\n", mode); loraListen(); }
}

// reliable send: same packet (same counter) up to LORA_MAX_ATTEMPTS, wait for an authenticated ACK
bool loraSendReliable(const uint8_t* pkt, size_t n, uint32_t ctr, bool critical, uint8_t* attemptsOut = nullptr, uint8_t maxAtt = LORA_MAX_ATTEMPTS) {
  if (!loraOk) { Serial.println("[LoRa] radio not available"); return false; }
  uint32_t at = skAirtimeMs(n, LORA_SF);
  if (!dutyAllows(at, critical)) { Serial.println("[LoRa] duty-cycle budget used up (non-critical message refused)"); return false; }
  for (uint8_t k = 1; k <= maxAtt; k++) {
    ackSeen = false;
    bool txOk = loraSend(pkt, n);
    Serial.printf("[LoRa TX] attempt %u/%u %s, waiting for ACK...\n", k, maxAtt, txOk ? "transmitted" : "NOT transmitted");
    uint32_t t0 = nowMs();
    while (nowMs() - t0 < (uint32_t)LORA_ACK_TIMEOUT_MS) {
      loraPoll();
      if (ackSeen && ackCtr == ctr) { if (attemptsOut) *attemptsOut = k; return true; }
      vibrateTick();
      delay(2);
    }
    delay(esp_random() & 0x7F);
  }
  if (attemptsOut) *attemptsOut = maxAtt;
  return false;
}

uint32_t nextCtr() {
  txCtr++;
  if (txCtr % 10 == 0) prefs.putUInt("tx", txCtr);
  return txCtr;
}

// Backup path: the SAME authenticated packet is also sent over Wi-Fi, so an alert still reaches the other node
// when LoRa is not working. The receiver processes each counter once (a later LoRa copy is a harmless duplicate).
void wifiAlertSend(const uint8_t* pkt, size_t n) {
  if (strcmp(linkState, "LOST") == 0) return;
  udpAlert.beginPacket(ipPeer, PORT_ALERT); udpAlert.write(pkt, n); udpAlert.endPacket();
  Serial.println("[WiFi] alert copy sent to the other node (backup path)");
}

void handleWifiPacket(const uint8_t* b, size_t n) {
  SkInfo in;
  if (!sk.open(b, n, in)) { authRejected++; Serial.println("[WiFi RX] alert copy rejected: authentication failed (different secrets.h?)"); return; }
  if (in.type == SK_ACK || in.src != PEER_ID) return;
  uint32_t last = rxLast[in.src];
  if (in.ctr < last) { replayRejected++; Serial.printf("[WiFi RX] REPLAY rejected (ctr %lu < %lu)\n", (unsigned long)in.ctr, (unsigned long)last); return; }
  if (in.ctr == last) return;                                // already handled
  rxLast[in.src] = in.ctr; saveRx(in.src);
  Serial.println("[WiFi RX] alert copy received over Wi-Fi");
  onDataFromPeer(in);
}

bool sendCode(uint8_t code, uint8_t arg = 0, uint8_t maxAtt = LORA_MAX_ATTEMPTS) {
  uint8_t pkt[SK_MAX_PACKET];
  uint32_t c = nextCtr();
  size_t n = sk.buildData(NODE_ID, c, code, arg, pkt);
  if (skIsCritical(code)) wifiAlertSend(pkt, n);
  uint8_t att = 0;
  uint32_t t0 = nowMs();
  Serial.printf("[LoRa TX] %s queued (counter %lu)\n", skCodeName(code), (unsigned long)c);
  bool ok = loraSendReliable(pkt, n, c, skIsCritical(code), &att, maxAtt);
  Serial.printf("[LoRa TX] %s -> node %u : %s  attempts=%u  time=%lu ms  airtime/packet=%lu ms\n", skCodeName(code), PEER_ID,
                ok ? "FINAL: ACKNOWLEDGED by peer" : "FINAL: FAILED (no ACK - peer off, out of range, or different secrets.h)", att, (unsigned long)(nowMs() - t0), (unsigned long)skAirtimeMs(n, LORA_SF));
  char b[32]; snprintf(b, sizeof(b), "%s %s", ok ? "SENT" : "FAIL", skCodeName(code)); showLast(b);
  return ok;
}

bool sendText(const char* s) {
  uint8_t pkt[SK_MAX_PACKET];
  uint32_t c = nextCtr();
  size_t len = strlen(s); if (len > SK_MAX_TEXT) len = SK_MAX_TEXT;
  size_t n = sk.buildText(NODE_ID, c, s, len, pkt);
  uint8_t att = 0;
  bool ok = loraSendReliable(pkt, n, c, false, &att);
  Serial.printf("[LoRa TX] TEXT \"%s\" : %s  attempts=%u\n", s, ok ? "DELIVERED + ACK" : "NO ACK", att);
  char b[32]; snprintf(b, sizeof(b), "%s TXT", ok ? "SENT" : "FAIL"); showLast(b);
  return ok;
}

bool loraBegin() {
  static bool spiStarted = false;
  if (!spiStarted) { SPI.begin(PIN_LORA_SCK, PIN_LORA_MISO, PIN_LORA_MOSI, PIN_LORA_NSS); spiStarted = true; }
  pinMode(PIN_LORA_NSS, OUTPUT); digitalWrite(PIN_LORA_NSS, HIGH);
  pinMode(PIN_LORA_RST, OUTPUT); digitalWrite(PIN_LORA_RST, LOW); delay(10); digitalWrite(PIN_LORA_RST, HIGH); delay(20);
  uint8_t ver = loraRegRead(REG_VERSION);
  if (ver != 0x12) {
    Serial.printf("[LoRa] chip check FAILED: version register = 0x%02x (a working SX1276/77/78 gives 0x12).\n", ver);
    Serial.println("       0x00 or 0xFF = no answer on SPI: check NSS(GPIO5) SCK(18) MISO(19) MOSI(23) RST(14), 3V3 power and GND. Ra-02 is 3.3 V only.");
    loraOk = false; return false;
  }
  int st = radio.begin(LORA_FREQ_MHZ, LORA_BW_KHZ, LORA_SF, LORA_CR, LORA_SYNC_WORD, LORA_POWER_DBM, 8);
  if (st != RADIOLIB_ERR_NONE) { Serial.printf("[LoRa] init failed, code %d  (check antenna, SX1278/SX1276 choice and frequency in config.h)\n", st); loraOk = false; return false; }
  radio.setCRC(true);
  loraOk = true;
  loraListen();
  Serial.printf("[LoRa] ready  chip 0x%02x  %.1f MHz  SF%d  BW%.0f  CR4/%d  %d dBm  (receive by SPI polling)\n", ver, LORA_FREQ_MHZ, LORA_SF, LORA_BW_KHZ, LORA_CR, LORA_POWER_DBM);
  return true;
}

// ------------------------------------------------------------------ MPU6050 + fall detector
uint8_t mpuAddr = 0x68;
float mpuAx = 0, mpuAy = 0, mpuAz = 0;

bool mpuInit() {
  bool found = false;
  const uint8_t addrs[2] = {0x68, 0x69};
  for (uint8_t i = 0; i < 2 && !found; i++) {
    Wire.beginTransmission(addrs[i]);
    if (Wire.endTransmission() == 0) { mpuAddr = addrs[i]; found = true; }
  }
  if (!found) return false;
  Wire.beginTransmission(mpuAddr); Wire.write(0x6B); Wire.write(0x00); Wire.endTransmission();   // wake
  delay(50);
  Wire.beginTransmission(mpuAddr); Wire.write(0x1C); Wire.write(0x10); Wire.endTransmission();   // +-8 g
  Wire.beginTransmission(mpuAddr); Wire.write(0x1A); Wire.write(0x02); Wire.endTransmission();   // 94 Hz low-pass (keeps impact peaks)
  Wire.beginTransmission(mpuAddr); Wire.write(0x19); Wire.write(0x04); Wire.endTransmission();   // 200 Hz sample rate
  return true;
}

uint8_t mpuWhoAmI() {
  Wire.beginTransmission(mpuAddr); Wire.write(0x75);
  if (Wire.endTransmission(false) != 0) return 0xFF;
  if (Wire.requestFrom((int)mpuAddr, 1) != 1) return 0xFF;
  return Wire.read();
}

bool mpuReadG(float& g) {
  Wire.beginTransmission(mpuAddr); Wire.write(0x3B);
  if (Wire.endTransmission(false) != 0) return false;
  if (Wire.requestFrom((int)mpuAddr, 6) != 6) return false;
  int16_t ax = (Wire.read() << 8) | Wire.read();
  int16_t ay = (Wire.read() << 8) | Wire.read();
  int16_t az = (Wire.read() << 8) | Wire.read();
  mpuAx = ax / 4096.0f; mpuAy = ay / 4096.0f; mpuAz = az / 4096.0f;
  g = sqrtf(mpuAx * mpuAx + mpuAy * mpuAy + mpuAz * mpuAz);
  return true;
}

enum FallState { F_IDLE, F_FREEFALL, F_STILL, F_CANCEL };
struct FallDetector {
  FallState st = F_IDLE;
  float t0 = 0, ffStart = -1, ffSeen = -100;
  float n = 0, sum = 0, sum2 = 0, peak = 0;
  // returns 0 nothing, 1 = FALL (send alert), 2 = CANCELLED
  int update(float t, float a, bool cancel) {
    switch (st) {
      case F_IDLE:
      case F_FREEFALL:
        if (a < FALL_FREEFALL_G) {
          if (ffStart < 0) ffStart = t;
          if (t - ffStart >= FALL_FREEFALL_S) ffSeen = t;
        } else ffStart = -1;
        if (a > FALL_IMPACT_G && (!FALL_REQUIRE_FREEFALL || t - ffSeen < FALL_IMPACT_TIMEOUT)) {
          st = F_STILL; t0 = t; peak = a; n = sum = sum2 = 0;
          Serial.printf("[Fall] impact %.1f g -> checking that the wearer stays still...\n", a);
        }
        break;
      case F_STILL:
        if (a > peak) peak = a;
        if (t - t0 >= 0.5f) { n++; sum += a; sum2 += a * a; }
        if (t - t0 >= 0.5f + FALL_STILL_S) {
          float mean = n ? sum / n : 0, var = n ? sum2 / n - mean * mean : 0;
          if (var < 0) var = 0;
          float sd = sqrtf(var);
          if (sd < FALL_STILL_STD && mean > 0.6f && mean < 1.5f) {
            st = F_CANCEL; t0 = t;
            Serial.printf("[Fall] POSSIBLE FALL (peak %.1f g, stillness sd %.2f g). %d s to cancel: flip the slide switch or type CANCEL\n", peak, sd, (int)FALL_CANCEL_WINDOW_S);
          } else {
            st = F_IDLE; ffStart = -1;
            Serial.printf("[Fall] ignored: movement continued (sd %.2f g, limit %.2f) - it was a bump, not a fall\n", sd, (float)FALL_STILL_STD);
          }
        }
        break;
      case F_CANCEL:
        if (cancel) { st = F_IDLE; ffStart = -1; return 2; }
        if (t - t0 >= FALL_CANCEL_WINDOW_S) { st = F_IDLE; ffStart = -1; return 1; }
        break;
    }
    return 0;
  }
  void forceWindow(float t) { st = F_CANCEL; t0 = t; }
  float remaining(float t) { return st == F_CANCEL ? FALL_CANCEL_WINDOW_S - (t - t0) : 0; }
} fall;

const char* fallName() {
  switch (fall.st) { case F_IDLE: return "IDLE"; case F_FREEFALL: return "IDLE"; case F_STILL: return "CHECK"; default: return "CANCEL?"; }
}

// Own task on core 0 (Wi-Fi core): sampling is never blocked by LoRa retries, display or serial commands.
static void fallTask(void*) {
  uint32_t logN = 0;
  for (;;) {
    float t = millis() / 1000.0f;
    bool cancel = fallCancelReq;
    if (fallForceReq) { fallForceReq = false; fall.forceWindow(t); }
    float g = 1.0f; bool ok = !mpuOk;                    // without a sensor FALLTEST still counts down
    if (mpuOk) {
      if (xSemaphoreTake(i2cMtx, pdMS_TO_TICKS(60)) == pdTRUE) { ok = mpuReadG(g); xSemaphoreGive(i2cMtx); }
      if (ok) mpuSamples++; else mpuFails++;
    }
    if (ok) {
      fallG = g;
      if (g < 0.4f || g > 1.6f) lastMotionMs = millis();
      int r = fall.update(t, g, cancel);
      if (cancel && (r == 2 || fall.st == F_IDLE)) fallCancelReq = false;
      if (r == 1) { Serial.println("[Fall] FALL confirmed (no cancel) - alert queued"); fallAlertPending = true; }
      if (r == 2) Serial.println("[Fall] cancelled by the wearer");
      if (fallLog && (++logN % 10) == 0) Serial.printf("[FallLog] g=%.2f  (x %.2f y %.2f z %.2f)  state %s\n", g, mpuAx, mpuAy, mpuAz, fallName());
    }
    vTaskDelay(pdMS_TO_TICKS(5));
  }
}

// ------------------------------------------------------------------ slide switch
bool swStable = false;          // true = SOS position (GND)
bool swRaw = false; uint32_t swChangeMs = 0;
bool sosActive = false; uint32_t lastSosSend = 0;

bool readSwitchSos() { return digitalRead(PIN_SWITCH) == LOW; }

// returns true on a debounced change; newState gets the new position
bool switchChanged(bool& newState) {
#if HAS_SWITCH
  bool r = readSwitchSos();
  if (r != swRaw) { swRaw = r; swChangeMs = nowMs(); }
  if (swRaw != swStable && nowMs() - swChangeMs > 60) { swStable = swRaw; newState = swStable; return true; }
#endif
  return false;
}

// ------------------------------------------------------------------ OLED
void oledInit() {
  oledOk = oled.begin(SSD1306_SWITCHCAPVCC, 0x3C);
  if (!oledOk) { Serial.println("[OLED] not found (0x3C) - continuing without display"); return; }
  oled.clearDisplay(); oled.setTextColor(SSD1306_WHITE); oled.setTextSize(1);
  oled.setCursor(0, 0); oled.println("SANKET starting..."); oled.display();
}

void oledDraw() {
  if (!oledOk) return;
  char l[32];
  oled.clearDisplay();
  oled.setTextSize(1); oled.setCursor(0, 0);
  if (fallbackActive) snprintf(l, sizeof(l), "NODE %c FALLBACK Wi:%s", NODE_ID == 1 ? 'A' : 'B', linkState);
  else snprintf(l, sizeof(l), "NODE %c  Wi-Fi:%s", NODE_ID == 1 ? 'A' : 'B', linkState);
  oled.println(l);
#if HAS_VOICE
  bool rx = (nowMs() - lastVoiceRxMs) < 400, tx = (nowMs() - lastVoiceTxMs) < 400;
  snprintf(l, sizeof(l), "%s  %s", aiMode ? "AI-relay" : "DIRECT", rx ? "<< RX" : (tx ? ">> TX" : "idle"));
#else
  snprintf(l, sizeof(l), "voice disabled");
#endif
  oled.println(l);
  oled.println(lastLora);
  if (peerFb && (nowMs() - peerFbMs < 150000)) { snprintf(l, sizeof(l), "PEER %c Wi-Fi %s!", NODE_ID == 1 ? 'B' : 'A', peerFb == 1 ? "WEAK" : "LOST"); oled.println(l); }
  else if (lastText[0]) { snprintf(l, sizeof(l), ">%.20s", lastText); oled.println(l); } else oled.println("");
  snprintf(l, sizeof(l), "SW:%s Fall:%s", swStable ? "SOS" : "SAFE", mpuOk ? fallName() : "n/a");
  oled.println(l);
  snprintf(l, sizeof(l), "RSSI %.0f  ok:%lu bad:%lu", lastRssi, (unsigned long)loraRxGood, (unsigned long)(authRejected + replayRejected));
  oled.println(l);
  bool peerAlert = peerAlertCode && (nowMs() - peerAlertMs < 30000);
  if (fall.st == F_CANCEL) {
    oled.fillRect(0, 40, 128, 24, SSD1306_WHITE); oled.setTextColor(SSD1306_BLACK);
    oled.setCursor(4, 42); oled.print("FALL! FLIP SWITCH"); oled.setCursor(4, 54); oled.printf("to cancel  %.0f s", fall.remaining(nowMs() / 1000.0f));
    oled.setTextColor(SSD1306_WHITE);
  } else if (peerAlert) {
    oled.fillRect(0, 40, 128, 24, SSD1306_WHITE); oled.setTextColor(SSD1306_BLACK);
    if (peerAlertCode == SK_FALL) { oled.setCursor(2, 42); oled.print("FALL DETECTED"); oled.setTextSize(2); oled.setCursor(4, 50); oled.printf("NODE %s", NODE_ID == 1 ? "B" : "A"); oled.setTextSize(1); }
    else { oled.setTextSize(2); oled.setCursor(4, 46); oled.printf("%s!", skCodeName(peerAlertCode)); oled.setTextSize(1); }
    oled.setTextColor(SSD1306_WHITE);
  }
  if (xSemaphoreTake(i2cMtx, pdMS_TO_TICKS(200)) == pdTRUE) { oled.display(); xSemaphoreGive(i2cMtx); }
}

// ------------------------------------------------------------------ Wi-Fi + heartbeat link monitor
void wifiBegin() {
  WiFi.persistent(false);
  if (NODE_ID == 1) {
    WiFi.mode(WIFI_AP);
    WiFi.softAPConfig(ipA, ipA, IPAddress(255, 255, 255, 0));
    WiFi.softAP(WIFI_SSID, WIFI_PASSWORD, WIFI_CHANNEL, 0, 4);
    Serial.printf("[WiFi] access point %s  IP %s\n", WIFI_SSID, WiFi.softAPIP().toString().c_str());
  } else {
    WiFi.mode(WIFI_STA);
    WiFi.config(ipB, ipA, IPAddress(255, 255, 255, 0));
    WiFi.begin(WIFI_SSID, WIFI_PASSWORD);
    Serial.printf("[WiFi] connecting to %s ...\n", WIFI_SSID);
  }
  WiFi.setSleep(false);
}

void wifiKeepAlive() {
  if (NODE_ID == 2 && WiFi.status() != WL_CONNECTED) {
    static uint32_t last = 0;
    if (nowMs() - last > 4000) {
      last = nowMs(); WiFi.disconnect(); WiFi.begin(WIFI_SSID, WIFI_PASSWORD);
      static uint8_t tries = 0;
      if (++tries % 5 == 0) Serial.println("[WiFi] Node B cannot join SANKET-NET: is Node A powered and flashed with NODE_ID 1, same secrets.h on both boards, 2.4 GHz?");
    }
  }
}

void heartbeatTick() {
  static uint32_t lastTx = 0;
  if (nowMs() - lastTx >= 250) {
    lastTx = nowMs();
    uint8_t p[8] = {'S', 'K', (uint8_t)NODE_ID, (uint8_t)(hbSeq >> 24), (uint8_t)(hbSeq >> 16), (uint8_t)(hbSeq >> 8), (uint8_t)hbSeq, 0};
    hbSeq++;
    udpHb.beginPacket(ipPeer, PORT_HEARTBEAT); udpHb.write(p, 8); udpHb.endPacket();
  }
  int len;
  while ((len = udpHb.parsePacket()) > 0) {
    uint8_t p[16]; int n = udpHb.read(p, sizeof(p));
    if (n >= 7 && p[0] == 'S' && p[1] == 'K' && p[2] == PEER_ID) {
      uint32_t s = ((uint32_t)p[3] << 24) | ((uint32_t)p[4] << 16) | ((uint32_t)p[5] << 8) | p[6];
      if (hbExpected && s >= hbExpected) { uint32_t gap = s - hbExpected; for (uint32_t i = 0; i < gap && i < 20; i++) { hbHist[hbHistN++ % 20] = 0; } }
      hbHist[hbHistN++ % 20] = 1; hbExpected = s + 1; hbLastMs = nowMs();
    }
  }
  // classify: GOOD >= 18/20, WEAK >= 10/20, else LOST  (also LOST after 2 s silence)
  uint8_t got = 0, cnt = hbHistN < 20 ? hbHistN : 20;
  for (uint8_t i = 0; i < cnt; i++) got += hbHist[i];
  const char* s = "LOST";
  if (hbLastMs && nowMs() - hbLastMs < 2000 && cnt >= 5) {
    float frac = (float)got / cnt;
    s = frac >= 0.9f ? "GOOD" : (frac >= 0.5f ? "WEAK" : "LOST");
  }
  static const char* prev = "LOST";
  if (strcmp(s, prev) != 0) { Serial.printf("[Link] Wi-Fi link %s -> %s\n", prev, s); prev = s; }
  linkState = s;
  // relay hello
  int hl;
  while ((hl = udpHello.parsePacket()) > 0) {
    char b[16] = {0}; udpHello.read((uint8_t*)b, sizeof(b) - 1);
    if (!strncmp(b, "SKRELAY", 7)) {
      IPAddress rip = udpHello.remoteIP();
      laptopIpRaw = (uint32_t)rip; lastHelloMs = nowMs();
      char ack[10]; snprintf(ack, sizeof(ack), "SKNODE%d", NODE_ID);     // lets the relay show "node reachable"
      udpHello.beginPacket(rip, PORT_TO_AI); udpHello.write((const uint8_t*)ack, strlen(ack)); udpHello.endPacket();
    }
  }
  bool ai = lastHelloMs && (nowMs() - lastHelloMs < 3000);
  if (ai != aiMode) { aiMode = ai; Serial.printf("[Voice] mode -> %s\n", ai ? "AI relay (laptop enhancement)" : "DIRECT (node to node)"); }
}

// ------------------------------------------------------------------ voice (own FreeRTOS task)
#if HAS_VOICE
#define RING_SIZE 4096                  // samples (256 ms)
static int16_t ringBuf[RING_SIZE];
static uint32_t ringW = 0, ringR = 0;   // used only inside voiceTask
static inline uint32_t ringFill() { return ringW - ringR; }

#if SEPARATE_SPEAKER_CLOCKS
#define SPK_PORT I2S_NUM_1
#else
#define SPK_PORT I2S_NUM_0
#endif
volatile uint8_t micSlotNow = (MIC_SLOT == 2) ? 1 : MIC_SLOT;
volatile uint32_t micClipBlocks = 0, micBlocks = 0;
volatile float micPeak = 0, micRmsSum = 0;
volatile uint32_t slotEnergy[2] = {0, 0};

static void i2sBegin() {
  i2s_config_t cfg = {};
  cfg.sample_rate = VOICE_RATE;
  cfg.bits_per_sample = I2S_BITS_PER_SAMPLE_32BIT;
  cfg.channel_format = I2S_CHANNEL_FMT_RIGHT_LEFT;
  cfg.communication_format = I2S_COMM_FORMAT_STAND_I2S;
  cfg.intr_alloc_flags = ESP_INTR_FLAG_LEVEL1;
  cfg.dma_buf_count = 4;
  cfg.dma_buf_len = VOICE_BLOCK;
  cfg.use_apll = false;
  cfg.tx_desc_auto_clear = true;
  i2s_pin_config_t pins = {};
  pins.mck_io_num = I2S_PIN_NO_CHANGE;
#if SEPARATE_SPEAKER_CLOCKS
  // port 0 = microphone (receive only), port 1 = speaker (transmit only), each with its own clock pins
  cfg.mode = (i2s_mode_t)(I2S_MODE_MASTER | I2S_MODE_RX);
  pins.bck_io_num = PIN_I2S_BCLK; pins.ws_io_num = PIN_I2S_WS;
  pins.data_out_num = I2S_PIN_NO_CHANGE; pins.data_in_num = PIN_I2S_MIC;
  i2s_driver_install(I2S_NUM_0, &cfg, 0, NULL);
  i2s_set_pin(I2S_NUM_0, &pins);
  i2s_config_t cs = cfg; cs.mode = (i2s_mode_t)(I2S_MODE_MASTER | I2S_MODE_TX);
  i2s_pin_config_t ps = {};
  ps.mck_io_num = I2S_PIN_NO_CHANGE; ps.bck_io_num = PIN_SPK_BCLK; ps.ws_io_num = PIN_SPK_LRC;
  ps.data_out_num = PIN_I2S_SPK; ps.data_in_num = I2S_PIN_NO_CHANGE;
  i2s_driver_install(I2S_NUM_1, &cs, 0, NULL);
  i2s_set_pin(I2S_NUM_1, &ps);
  i2s_zero_dma_buffer(I2S_NUM_1);
#else
  cfg.mode = (i2s_mode_t)(I2S_MODE_MASTER | I2S_MODE_TX | I2S_MODE_RX);
  pins.bck_io_num = PIN_I2S_BCLK; pins.ws_io_num = PIN_I2S_WS;
  pins.data_out_num = PIN_I2S_SPK; pins.data_in_num = PIN_I2S_MIC;
  i2s_driver_install(I2S_NUM_0, &cfg, 0, NULL);
  i2s_set_pin(I2S_NUM_0, &pins);
  i2s_zero_dma_buffer(I2S_NUM_0);
#endif
}

static void sendVoice(const int16_t* s, uint32_t seq) {
  uint8_t pkt[6 + VOICE_BLOCK * 2];
  pkt[0] = seq >> 24; pkt[1] = seq >> 16; pkt[2] = seq >> 8; pkt[3] = seq;
  pkt[4] = VOICE_BLOCK >> 8; pkt[5] = VOICE_BLOCK & 0xFF;
  for (int i = 0; i < VOICE_BLOCK; i++) { pkt[6 + 2 * i] = s[i] & 0xFF; pkt[7 + 2 * i] = (s[i] >> 8) & 0xFF; }   // little-endian int16
  IPAddress dst; uint16_t port;
  if (aiMode && laptopIpRaw) { dst = IPAddress(laptopIpRaw); port = PORT_TO_AI; } else { dst = ipPeer; port = PORT_VOICE; }
  udpVoice.beginPacket(dst, port); udpVoice.write(pkt, sizeof(pkt)); udpVoice.endPacket();
  voicePktsTx++; lastVoiceTxMs = nowMs();
}

static void pollVoiceUdp() {
  WiFiUDP* socks[2] = {&udpVoice, &udpAI};
  for (int k = 0; k < 2; k++) {
    int len;
    while ((len = socks[k]->parsePacket()) > 0) {
      static uint8_t buf[6 + VOICE_BLOCK * 2 + 16];
      int n = socks[k]->read(buf, sizeof(buf));
      if (n < 6) continue;
      int cnt = (buf[4] << 8) | buf[5];
      if (cnt <= 0 || cnt > VOICE_BLOCK || n < 6 + cnt * 2) continue;
      for (int i = 0; i < cnt; i++) {
        if (ringFill() >= RING_SIZE) break;
        ringBuf[ringW % RING_SIZE] = (int16_t)(buf[6 + 2 * i] | (buf[7 + 2 * i] << 8));
        ringW++;
      }
      voicePktsRx++; lastVoiceRxMs = nowMs();
    }
  }
}

static void voiceTask(void*) {
  static int32_t micBuf[VOICE_BLOCK * 2];
  static int32_t spkBuf[VOICE_BLOCK * 2];
  static int16_t mic16[VOICE_BLOCK];
  uint32_t seq = 0, hang = 0, toneSample = 0, autoBlocks = 0;
  bool playing = false;
  float dcX = 0, dcY = 0;
  for (;;) {
    size_t br = 0;
    i2s_read(I2S_NUM_0, micBuf, sizeof(micBuf), &br, portMAX_DELAY);
    int frames = br / 8;
    double e = 0;
#if MIC_SLOT == 2
    if (autoBlocks < 120) {                                   // first ~2 s: find which slot carries the microphone
      for (int i = 0; i < frames; i++) {
        slotEnergy[0] += (uint32_t)abs(micBuf[2 * i] >> 12);
        slotEnergy[1] += (uint32_t)abs(micBuf[2 * i + 1] >> 12);
      }
      if (++autoBlocks == 120) {
        micSlotNow = (slotEnergy[1] > slotEnergy[0]) ? 1 : 0;
        Serial.printf("[Mic] automatic slot choice: %s (energy L=%lu R=%lu)\n", micSlotNow ? "RIGHT" : "LEFT", (unsigned long)slotEnergy[0], (unsigned long)slotEnergy[1]);
      }
    }
#endif
    float pk = 0;
    for (int i = 0; i < VOICE_BLOCK; i++) {
      int32_t raw = (i < frames) ? (micBuf[2 * i + micSlotNow] >> MIC_SHIFT) : 0;
      float x = (float)raw;
      float y = x - dcX + 0.995f * dcY; dcX = x; dcY = y;        // remove DC offset
      int32_t v = (int32_t)y;
      if (v > 32767) v = 32767;
      if (v < -32768) v = -32768;
      mic16[i] = (int16_t)v; e += (double)v * v;
      if (abs(v) > pk) pk = abs(v);
    }
    float rms = sqrtf((float)(e / VOICE_BLOCK));
    micRmsNow = rms;
    micBlocks++; micRmsSum += rms;
    if (pk > micPeak) micPeak = pk;
    if (pk >= 32000) micClipBlocks++;

    pollVoiceUdp();

    // ---- playback (speaker)
    bool toneOn = nowMs() < toneUntilMs && toneFreq > 0;
    if (!playing && ringFill() >= (uint32_t)PREBUFFER_BLOCKS * VOICE_BLOCK) playing = true;
    if (playing && ringFill() < VOICE_BLOCK) { playing = false; voiceUnderruns++; }
    for (int i = 0; i < VOICE_BLOCK; i++) {
      int32_t s = 0;
      if (toneOn) { s = (int32_t)(9000.0f * sinf(2.0f * PI * toneFreq * (toneSample++) / VOICE_RATE)); }
      else if (playing) { s = ringBuf[ringR % RING_SIZE]; ringR++; s = s * SPK_GAIN_X100 / 100; if (s > 20000) s = 20000 + (s - 20000) / 4; else if (s < -20000) s = -20000 + (s + 20000) / 4; if (s > 32767) s = 32767; if (s < -32768) s = -32768; }
      int32_t w = s << 16;
      spkBuf[2 * i] = w; spkBuf[2 * i + 1] = w;                   // same sample on both slots -> full volume on the mono amp
    }
    size_t bw = 0;
    i2s_write(SPK_PORT, spkBuf, sizeof(spkBuf), &bw, portMAX_DELAY);

    // ---- transmit (half duplex: never transmit while we are receiving / playing / ringing)
    bool receiving = (nowMs() - lastVoiceRxMs < 300) || playing || toneOn;
    bool linkUp = (NODE_ID == 1) ? (WiFi.softAPgetStationNum() > 0) : (WiFi.status() == WL_CONNECTED);
    if (rms > VAD_THRESHOLD) hang = VAD_HANGOVER_BLOCKS; else if (hang) hang--;
    if (!receiving && hang && linkUp) sendVoice(mic16, seq++);
  }
}
#endif

// ------------------------------------------------------------------ serial commands
void printStatus() {
  Serial.println("------------- STATUS -------------");
  Serial.printf("node %d (%s)   peer %d\n", NODE_ID, NODE_ID == 1 ? "Wi-Fi AP" : "Wi-Fi client", PEER_ID);
  Serial.printf("mic level now: RMS %.0f  (speech must exceed VAD_THRESHOLD=%d to be sent)\n", (float)micRmsNow, VAD_THRESHOLD);
  Serial.printf("Wi-Fi link: %s   voice mode: %s   voice pkts rx/tx: %lu/%lu  underruns: %lu\n", linkState, aiMode ? "AI relay" : "DIRECT",
                (unsigned long)voicePktsRx, (unsigned long)voicePktsTx, (unsigned long)voiceUnderruns);
  Serial.printf("LoRa: %s  tx=%lu  rx_ok=%lu  auth_rejected=%lu  replay_rejected=%lu  tx_ctr=%lu  rx_last_peer=%lu\n", loraOk ? "ready" : "NOT READY",
                (unsigned long)loraTxCount, (unsigned long)loraRxGood, (unsigned long)authRejected, (unsigned long)replayRejected,
                (unsigned long)txCtr, (unsigned long)rxLast[PEER_ID]);
  Serial.printf("airtime used last hour: %lu ms of %lu ms budget\n", (unsigned long)dutyUsedMs(), (unsigned long)(36000.0 * DUTY_LIMIT_PERCENT));
  if (loraOk) Serial.printf("LoRa chip version 0x%02x  mode %u  raw packets received %lu  crc errors %lu  tx failures %lu  receive restarts %lu  RSSI now %d dBm\n",
                loraRegRead(REG_VERSION), loraRegRead(REG_OPMODE) & 7, (unsigned long)loraRawRx, (unsigned long)loraCrcErr, (unsigned long)loraTxFail, (unsigned long)loraHeals, (int)loraRegRead(REG_RSSI) - 164);
  Serial.printf("Fallback mode: %s   fall sensor samples %lu (failed reads %lu)  g now %.2f\n", fallbackActive ? "ACTIVE (Wi-Fi down, LoRa carries alerts)" : "off", (unsigned long)mpuSamples, (unsigned long)mpuFails, (float)fallG);
  Serial.printf("OLED %s  MPU6050 %s  switch %s  fall state %s\n", oledOk ? "ok" : "missing", mpuOk ? "ok" : "missing", swStable ? "SOS" : "SAFE", fallName());
  Serial.println("----------------------------------");
}

void selfTest() {
  static const uint8_t K[16] = {0x00,0x11,0x22,0x33,0x44,0x55,0x66,0x77,0x88,0x99,0xaa,0xbb,0xcc,0xdd,0xee,0xff};
  SkCrypto t; t.begin(K);
  uint8_t b[SK_MAX_PACKET]; size_t n;
  auto hex = [&](const char* name) { Serial.print(name); Serial.print(' '); for (size_t i = 0; i < n; i++) Serial.printf("%02x", b[i]); Serial.println(); };
  n = t.buildData(1, 5, SK_HELP, 0, b); hex("DATA");
  n = t.buildData(2, 70000, SK_FALL, 3, b); hex("DATA2");
  n = t.buildAck(2, 1, 5, b); hex("ACK");
  n = t.buildText(1, 9, "Hello Node B", 12, b); hex("TEXT");
  Serial.println("Compare with:  python check_vectors.py   (all four lines must be identical)");
}

void handleSerial() {
  if (!Serial.available()) return;
  String line = Serial.readStringUntil('\n'); line.trim();
  if (!line.length()) return;
  String up = line; up.toUpperCase();
  if (up.startsWith("KW ")) {
    // keyword event from the laptop relay:  KW MEDIC   (same words as SEND). Duplicate suppression: same word within 8 s is ignored
    uint8_t c = skCodeFromName(line.substring(3).c_str());
    static uint32_t kwLastMs[10] = {0};
    if (!c || c > 9) Serial.println("[KW] unknown word - ignored");
    else if (kwLastMs[c] && nowMs() - kwLastMs[c] < 8000) Serial.printf("[KW] %s duplicate within 8 s - suppressed\n", skCodeName(c));
    else {
      kwLastMs[c] = nowMs();
      Serial.printf("[KW] keyword %s received from relay -> sending over LoRa (works with Wi-Fi good, weak or lost)\n", skCodeName(c));
      vibrate(1, 120, 60);
      bool ok = sendCode(c);
      Serial.printf("[KW] %s final: %s\n", skCodeName(c), ok ? "DELIVERED (ACK received)" : "FAILED (no ACK)");
    }
    return;
  }
  if (up.startsWith("SEND ")) {
    uint8_t c = skCodeFromName(line.substring(5).c_str());
    if (!c) Serial.println("unknown word. use: MAYDAY MEDIC FIRE HELP STATUS OK CANCEL SOS FALL"); else sendCode(c);
  } else if (up.startsWith("TEXT ")) sendText(line.substring(5).c_str());
  else if (up == "PING") { uint32_t t = nowMs(); bool ok = sendCode(SK_STATUS); Serial.printf("[PING] %s  round trip %lu ms\n", ok ? "reply" : "no reply", (unsigned long)(nowMs() - t)); }
  else if (up == "STATUS") printStatus();
  else if (up == "FALLTEST") { fallForceReq = true; Serial.println("[Fall] test: countdown started (flip the slide switch or type CANCEL to cancel)"); vibrate(2, 200, 100); }
  else if (up == "CANCEL") { if (fall.st == F_CANCEL) { fallCancelReq = true; } else sendCode(SK_CANCEL); }
  else if (up == "RESETCTR") { rxLast[1] = rxLast[2] = 0; prefs.putUInt("rx1", 0); prefs.putUInt("rx2", 0); Serial.println("[Counters] peer replay counters cleared"); }
  else if (up == "MIC") {
#if HAS_VOICE
    Serial.println("[MIC] speak normally for 3 seconds...");
    uint32_t b0 = micBlocks, c0 = micClipBlocks; float r0 = micRmsSum; micPeak = 0;
    delay(3000);
    uint32_t nb = micBlocks - b0; float avg = nb ? (micRmsSum - r0) / nb : 0;
    float pc = 100.0f * (micClipBlocks - c0) / (nb ? nb : 1);
    Serial.printf("[MIC] slot %s  average RMS %.0f  peak %.0f / 32767  clipped blocks %.1f %%\n", micSlotNow ? "RIGHT" : "LEFT", avg, (float)micPeak, pc);
    if (micPeak < 500) Serial.println("[MIC] almost silent: check INMP441 wiring (SD->GPIO33, SCK->26, WS->25, VDD 3V3, GND) or lower MIC_SHIFT by 1");
    else if (pc > 1.0f || micPeak > 30000) Serial.println("[MIC] too loud / clipping: RAISE MIC_SHIFT by 1 (e.g. 16 -> 17) or move the mic away from the speaker");
    else if (avg < 150) Serial.println("[MIC] a bit quiet: LOWER MIC_SHIFT by 1 (e.g. 16 -> 15)");
    else Serial.println("[MIC] level is good");
#else
    Serial.println("voice disabled");
#endif
  }
  else if (up == "MPU") {
    if (!mpuOk) { Serial.println("[MPU] not found at 0x68/0x69. Check SDA=GPIO21, SCL=GPIO22, VCC 3V3, GND"); }
    else {
      Serial.printf("[MPU] address 0x%02x  WHO_AM_I 0x%02x (0x68 normal; 0x70-0x72 are also fine)  samples %lu  failed reads %lu\n", mpuAddr, mpuWhoAmI(), (unsigned long)mpuSamples, (unsigned long)mpuFails);
      Serial.printf("[MPU] lying still g must be about 1.00: now %.2f  (x %.2f y %.2f z %.2f)  fall state %s\n", (float)fallG, mpuAx, mpuAy, mpuAz, fallName());
    }
  }
  else if (up == "FALLLOG") { fallLog = !fallLog; Serial.printf("[Fall] live g log %s (shake the board; a fall = a spike above %.1f g then stillness)\n", fallLog ? "ON" : "OFF", (float)FALL_IMPACT_G); }
  else if (up == "LORARAW") { loraRawLog = !loraRawLog; Serial.printf("[LoRa] raw packet log %s\n", loraRawLog ? "ON" : "OFF"); }
  else if (up == "LORATEST") {
    Serial.printf("[LoRa] chip version 0x%02x (must be 0x12)  mode %u (5 = receiving)  %.1f MHz\n", loraRegRead(REG_VERSION), loraRegRead(REG_OPMODE) & 7, LORA_FREQ_MHZ);
    int mn = 0, mx = -200;
    for (int i = 0; i < 300; i++) { int r = (int)loraRegRead(REG_RSSI) - 164; if (r < mn) mn = r; if (r > mx) mx = r; delay(10); }
    Serial.printf("[LoRa] background RSSI over 3 s: %d .. %d dBm (about -120 or lower = quiet band, working receiver)\n", mn, mx);
    Serial.printf("[LoRa] packets heard so far: %lu good, %lu bad CRC, %lu rejected. Now sending a PING to the other node (it must be powered)...\n", (unsigned long)loraRxGood, (unsigned long)loraCrcErr, (unsigned long)(authRejected + replayRejected));
    bool ok = sendCode(SK_STATUS);
    Serial.println(ok ? "[LoRa] TEST PASSED: both directions work" : "[LoRa] TEST FAILED: no ACK. Type LORARAW on the OTHER board and send again: if it hears nothing the antenna/frequency/wiring is at fault; if it hears bytes but rejects them, secrets.h differs");
  }
  else if (up == "LINK") Serial.printf("[Link] Wi-Fi %s   fallback %s   voice mode %s\n", linkState, fallbackActive ? "ACTIVE" : "off", aiMode ? "AI relay" : "DIRECT");
  else if (up == "SELFTEST") selfTest();
  else if (up == "VIB") vibrate(3, 200, 150);
  else if (up == "TONE") playTone(1500, 500);
  else Serial.println("commands: KW <WORD> | SEND <WORD> | TEXT <message> | PING | STATUS | FALLTEST | CANCEL | RESETCTR | SELFTEST | VIB | TONE | MIC | MPU | FALLLOG | LORATEST | LORARAW | LINK");
}

// ------------------------------------------------------------------ setup / loop
void setup() {
  Serial.begin(115200);
  delay(300);
  Serial.printf("\n=== SANKET node %d (%s) starting ===\n", NODE_ID, NODE_ID == 1 ? "A, Wi-Fi access point" : "B, Wi-Fi client");
#if HAS_VIBRATION
  pinMode(PIN_MOTOR, OUTPUT); digitalWrite(PIN_MOTOR, LOW);
#endif
#if HAS_SWITCH
  pinMode(PIN_SWITCH, INPUT);
  swRaw = swStable = readSwitchSos();
#endif
  i2cMtx = xSemaphoreCreateMutex();
  Wire.begin(PIN_I2C_SDA, PIN_I2C_SCL);
  Wire.setClock(400000);
  oledInit();
  mpuOk = mpuInit();
  Serial.printf("[MPU6050] %s\n", mpuOk ? "ready (fall detection ON)" : "not found - fall detection OFF");

  sk.begin(SANKET_KEY);
  prefs.begin("sanket", false);
  txCtr = prefs.getUInt("tx", 0) + 20;       // jump ahead so a reboot can never reuse a counter
  prefs.putUInt("tx", txCtr);
  rxLast[1] = prefs.getUInt("rx1", 0);
  rxLast[2] = prefs.getUInt("rx2", 0);

  loraBegin();
  wifiBegin();
  udpVoice.begin(PORT_VOICE); udpAI.begin(PORT_FROM_AI); udpHello.begin(PORT_HELLO); udpHb.begin(PORT_HEARTBEAT); udpAlert.begin(PORT_ALERT);

#if HAS_VOICE
  i2sBegin();
  xTaskCreatePinnedToCore(voiceTask, "voice", 8192, NULL, 3, NULL, 1);
  Serial.println("[Voice] I2S started (half-duplex automatic push-to-talk by voice detection)");
#endif
  xTaskCreatePinnedToCore(fallTask, "fall", 4096, NULL, 2, NULL, 0);
  printStatus();
  Serial.println("type a command, e.g.  SEND HELP   or   TEXT hello");
}

// ---- dashboard telemetry: one JSON line every 2 s, prefixed '@T ' (the SANKET backend reads it) ----
void telemetryTick() {
  static uint32_t next = 0;
  if (nowMs() < next) return;
  next = nowMs() + 2000;
  char bat[16] = "null";
#if HAS_VBAT
  { uint32_t mv = 0; for (int i = 0; i < 8; i++) mv += analogReadMilliVolts(PIN_VBAT); mv /= 8; snprintf(bat, sizeof(bat), "%.2f", (mv / 1000.0f) * VBAT_DIVIDER); }
#endif
  char mp[96] = "null";
  if (mpuOk) snprintf(mp, sizeof(mp), "{\"ax\":%.2f,\"ay\":%.2f,\"az\":%.2f,\"g\":%.2f}", mpuAx, mpuAy, mpuAz, (float)fallG);
  Serial.printf("@T {\"node_id\":\"NODE_%c\",\"uptime_s\":%lu,\"wifi\":\"%s\",\"fallback\":%s,\"voice_mode\":\"%s\","
                "\"lora_ok\":%s,\"rssi\":%.0f,\"snr\":%.1f,\"rx_good\":%lu,\"auth_rejected\":%lu,\"replay_rejected\":%lu,\"tx_count\":%lu,"
                "\"sos_switch\":%s,\"mic_peak\":%.0f,\"battery_voltage\":%s,\"mpu6050\":%s,\"fall_state\":\"%s\"}\n",
                NODE_ID == 1 ? 'A' : 'B', (unsigned long)(nowMs() / 1000), linkState, fallbackActive ? "true" : "false", aiMode ? "AI" : "DIRECT",
                loraOk ? "true" : "false", lastRssi, lastSnr, (unsigned long)loraRxGood, (unsigned long)authRejected, (unsigned long)replayRejected,
                (unsigned long)loraTxCount, readSwitchSos() ? "true" : "false", (float)micPeak, bat, mp, mpuOk ? fallName() : "n/a");
  micPeak = 0;                                   // so the dashboard shows the level of the last 2 s, not an all-time maximum
}

void loop() {
  static uint32_t lastDraw = 0, notGoodSince = 0, fbNext = 0; static uint8_t fbFail = 0;
  handleSerial();
  loraPoll();
  { int pn = udpAlert.parsePacket(); if (pn > 0) { uint8_t wb[SK_MAX_PACKET + 8]; if (pn <= (int)sizeof(wb)) { int r = udpAlert.read(wb, sizeof(wb)); if (r > 0) handleWifiPacket(wb, (size_t)r); } else udpAlert.flush(); } }
  loraHeal();
  heartbeatTick();
  wifiKeepAlive();
  vibrateTick();
  telemetryTick();

  // switch
  bool sw;
  if (switchChanged(sw)) {
    if (fall.st == F_CANCEL) {
      fallCancelReq = true; Serial.println("[Fall] slide switch flipped -> cancelling");
    } else if (sw) {
      sosActive = true; lastSosSend = nowMs();
      Serial.println("[Switch] SOS position");
      vibrate(2, 200, 100); sendCode(SK_SOS);
    } else {
      Serial.println("[Switch] SAFE position");
      if (sosActive) { sosActive = false; sendCode(SK_CANCEL); }
    }
  }
  if (sosActive && swStable && nowMs() - lastSosSend > 20000) { lastSosSend = nowMs(); sendCode(SK_SOS); }   // repeat while the switch stays on SOS

  // fall alert queued by the fall task (confirmed: nobody cancelled)
  if (fallAlertPending) { fallAlertPending = false; vibrate(3, 300, 150); playTone(1800, 700); sendCode(SK_FALL); }
  static uint32_t lastPulse = 0;
  if (fall.st == F_CANCEL && nowMs() - lastPulse > 1000) { lastPulse = nowMs(); vibrate(1, 120, 50); playTone(900, 120); }

  // Wi-Fi -> LoRa fallback: link not GOOD for FALLBACK_AFTER_S seconds
  if (strcmp(linkState, "GOOD") == 0) {
    if (fallbackActive) { fallbackActive = false; Serial.println("[Fallback] Wi-Fi link GOOD again - fallback OFF"); showLast("WiFi restored"); }
    notGoodSince = 0;
  } else {
    if (!notGoodSince) notGoodSince = nowMs();
    if (!fallbackActive && nowMs() - notGoodSince > (uint32_t)FALLBACK_AFTER_S * 1000UL) {
      fallbackActive = true; fbNext = nowMs() + 2000 + (uint32_t)NODE_ID * 7000UL;   // staggered per node so the two boards never transmit together
      Serial.printf("[Fallback] Wi-Fi link %s for %d s -> LoRa FALLBACK ACTIVE (emergency codes and text still work over LoRa)\n", linkState, FALLBACK_AFTER_S);
    }
    if (fallbackActive && FALLBACK_STATUS_S > 0 && (int32_t)(nowMs() - fbNext) >= 0) {
      uint32_t every = (uint32_t)FALLBACK_STATUS_S * 1000UL * (fbFail >= 3 ? 5 : 1);      // peer silent: slow down
      fbNext = nowMs() + every;
      if (nowMs() - lastLoraRxMs < 30000 && lastLoraRxMs) Serial.println("[Fallback] peer was heard on LoRa in the last 30 s - STATUS not needed");
      else {
        bool ok = sendCode(SK_STATUS, strcmp(linkState, "WEAK") == 0 ? 1 : 2, 2);       // best effort: 2 tries, never blocks the loop for long
        fbFail = ok ? 0 : (fbFail < 250 ? fbFail + 1 : fbFail);
        if (!ok && fbFail == 3) Serial.println("[Fallback] peer does not answer over LoRa (powered? same secrets.h? antenna?) - STATUS slowed to every 5 min. SOS/keywords are still sent at once");
      }
    }
  }

  // OLED: redraw about once a second; paused while the wearer is moving hard so it never delays the fall sensor
  bool moving = (nowMs() - lastMotionMs < 1500) && fall.st != F_CANCEL;
  uint32_t drawEvery = (fall.st == F_CANCEL) ? 500 : 1000;
  if (nowMs() - lastDraw > drawEvery && !moving) { lastDraw = nowMs(); oledDraw(); }
  delay(1);
}
