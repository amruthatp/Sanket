// config.h  -  the ONLY file you normally edit.  Change NODE_ID, then upload to each board.
#pragma once

// ============================ WHICH BOARD IS THIS? ============================
#include "node_id.h"               // NODE_ID lives in node_id.h so that updates never reset it. Edit THAT file per board.

// ============================ OPTIONAL PARTS ==================================
#define HAS_VOICE          1       // 1 = Wi-Fi voice (INMP441 + MAX98357A).  0 = LoRa/OLED/fall only
#define HAS_SWITCH         1       // 3-terminal slide switch on PIN_SWITCH (GND = SOS, 3V3 = SAFE)
#define HAS_VIBRATION      1       // vibration motor + transistor on PIN_MOTOR (GPIO16). 0 if you did not fit it
// OLED (0x3C) and MPU6050 (0x68) are detected automatically; if missing the firmware simply skips them.

// ============================ LoRa MODULE =====================================
// Ra-02 = SX1278 (433 MHz band).  If your module says SX1276 / 868 / 915 MHz set both lines below.
#define LORA_IS_SX1278     1       // 1 = SX1278 (Ra-02)      0 = SX1276
#define LORA_FREQ_MHZ      433.0   // 433.0 for Ra-02.  For an 865-867 MHz SX1276 module use 866.0
#define LORA_BW_KHZ        125.0
#define LORA_SF            9
#define LORA_CR            5       // 5 = coding rate 4/5
#define LORA_POWER_DBM     10      // keep the antenna connected BEFORE powering the board
#define LORA_SYNC_WORD     0x12
#define LORA_ACK_TIMEOUT_MS 1500
#define LORA_MAX_ATTEMPTS  4
#define DUTY_ENFORCE       1       // 1 = enforce the 1 % airtime budget for non-critical messages
#define DUTY_LIMIT_PERCENT 1.0

// ============================ PIN MAP (same on both boards) ===================
// Wiring that worked on your hardware (separate I2S buses for mic and speaker).
// If you wired the speaker to the SAME clock pins as the mic, set SEPARATE_SPEAKER_CLOCKS to 0
// and use PIN_SPK_BCLK 26 / PIN_SPK_LRC 25 (shared with the mic).
#define PIN_LORA_NSS   5
#define PIN_LORA_SCK   18
#define PIN_LORA_MISO  19
#define PIN_LORA_MOSI  23
#define PIN_LORA_RST   14
#define PIN_LORA_DIO0  27          // only used as a hint; the firmware also polls the radio over SPI

#define PIN_I2C_SDA    21          // OLED + MPU6050
#define PIN_I2C_SCL    22

#define PIN_I2S_BCLK   26          // INMP441 SCK
#define PIN_I2S_WS     25          // INMP441 WS
#define PIN_I2S_MIC    33          // INMP441 SD
#define SEPARATE_SPEAKER_CLOCKS 1  // 1 = speaker on its own pins below (I2S port 1)   0 = speaker shares BCLK/WS above
#define PIN_SPK_BCLK   13          // MAX98357A BCLK
#define PIN_SPK_LRC    4           // MAX98357A LRC
#define PIN_I2S_SPK    32          // MAX98357A DIN
#define MIC_SLOT       2           // 0 = left slot, 1 = right slot, 2 = AUTO (picks the louder slot at boot)

#define PIN_MOTOR      16          // vibration-motor transistor base (through 1 kOhm)
#define HAS_VBAT       0           // 1 only after wiring a battery divider (2 x 100k) to PIN_VBAT; 0 = dashboard shows 'not measured'
#define PIN_VBAT       35          // ADC1 input-only pin, free on this board. Divider: Vbat -> 100k -> GPIO35 -> 100k -> GND
#define VBAT_DIVIDER   2.0f
#define PIN_SWITCH     34          // slide switch middle terminal (outer: GND = SOS, 3V3 = SAFE). GPIO34 has no pull-up: that is fine

// ============================ WI-FI ===========================================
#define WIFI_SSID      "SANKET-NET"
#define WIFI_CHANNEL   6
// Node A = access point 192.168.4.1, Node B = client 192.168.4.50 (fixed addresses; .50 can never clash
// with the .2 .3 .4 addresses the access point hands out to your laptop/phone)
#define IP_A           192,168,4,1
#define IP_B           192,168,4,50
#define PORT_VOICE     4210        // node <-> node direct voice
#define PORT_FROM_AI   4211        // laptop relay -> node (enhanced voice)
#define PORT_TO_AI     4212        // node -> laptop relay (raw voice)
#define PORT_HELLO     4213        // laptop relay announces itself here
#define PORT_HEARTBEAT 4214        // node <-> node link check
#define PORT_ALERT     4215        // node <-> node: copy of each critical alert over Wi-Fi (backup for LoRa)

// ============================ VOICE TUNING ====================================
#define VOICE_RATE     16000       // must stay 16000 (model sample rate)
#define VOICE_BLOCK    256         // samples per packet = 16 ms = model hop (must stay 256)
#define MIC_SHIFT      16          // INMP441 gain: smaller = louder, bigger = quieter (try 15..16). Run MIC and check level
#define SPK_GAIN_X100  260         // speaker gain in percent (100 = unchanged)
#define VAD_THRESHOLD  300         // microphone RMS (0..32767) above which we count it as speech
#define VAD_HANGOVER_BLOCKS 20     // keep transmitting 20 x 16 ms after speech stops
#define PREBUFFER_BLOCKS 3         // jitter buffer: start playing after 3 blocks (48 ms)

// ============================ FALL DETECTION ==================================
#define FALL_REQUIRE_FREEFALL 0    // 0 = an impact followed by stillness is enough (recommended, much more reliable)
                                   // 1 = also demand a free-fall phase before the impact (stricter)
#define FALL_FREEFALL_G     0.5
#define FALL_FREEFALL_S     0.05
#define FALL_IMPACT_G       2.2
#define FALL_IMPACT_TIMEOUT 1.0
#define FALL_STILL_S        1.5
#define FALL_STILL_STD      0.20
#define FALL_CANCEL_WINDOW_S 10.0  // time to flip the slide switch (any change) to cancel

// ============================ FALLBACK (Wi-Fi -> LoRa) ========================
#define FALLBACK_AFTER_S    4          // Wi-Fi link not GOOD for this long -> FALLBACK mode (LoRa carries the alerts)
#define FALLBACK_STATUS_S   60         // in FALLBACK send a small LoRa STATUS to the peer this often (0 = never)
