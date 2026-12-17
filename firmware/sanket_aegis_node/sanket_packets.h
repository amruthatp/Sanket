// sanket_packets.h
// Secure LoRa packet layer. Byte-for-byte compatible with sanket/lora.py.
//
//  DATA : hdr = [0x01, src, ctr(4, big-endian)]            body = AES-GCM([code, arg])      -> 6 + 2 + 16 = 24 bytes
//  ACK  : hdr = [0x02, acker, acked_src, ctr(4)]            body = AES-GCM([])               -> 7 + 0 + 16 = 23 bytes
//  TEXT : hdr = [0x03, src, ctr(4)]                         body = AES-GCM(text bytes)       -> 6 + n + 16
//  nonce (12 bytes) = [type, src, ctr(4), extra, 0,0,0,0,0]   (extra = acked_src for ACK, else 0)
//  AAD = the header.  Tag = 16 bytes appended after the ciphertext.
//
// This file has no Arduino dependency, so it is also tested on a PC (firmware/host_test).
#pragma once
#include <stdint.h>
#include <stddef.h>
#include <string.h>
#include "mbedtls/gcm.h"

#define SK_DATA 0x01
#define SK_ACK  0x02
#define SK_TEXT 0x03

#define SK_TAG        16
#define SK_DATA_HDR   6
#define SK_ACK_HDR    7
#define SK_MAX_TEXT   40
#define SK_MAX_PACKET (SK_DATA_HDR + SK_MAX_TEXT + SK_TAG)

// emergency codes (same numbers as CODES in sanket/lora.py)
#define SK_MAYDAY 1
#define SK_MEDIC  2
#define SK_FIRE   3
#define SK_HELP   4
#define SK_STATUS 5
#define SK_OK     6
#define SK_CANCEL 7
#define SK_SOS    8
#define SK_FALL   9

static inline const char* skCodeName(uint8_t c) {
  switch (c) {
    case SK_MAYDAY: return "MAYDAY";
    case SK_MEDIC:  return "MEDIC";
    case SK_FIRE:   return "FIRE";
    case SK_HELP:   return "HELP";
    case SK_STATUS: return "STATUS";
    case SK_OK:     return "OK";
    case SK_CANCEL: return "CANCEL";
    case SK_SOS:    return "SOS";
    case SK_FALL:   return "FALL";
    default:        return "?";
  }
}

// returns code number for a word (case-insensitive), or 0 if unknown
static inline uint8_t skCodeFromName(const char* w) {
  static const char* names[] = {"", "MAYDAY", "MEDIC", "FIRE", "HELP", "STATUS", "OK", "CANCEL", "SOS", "FALL"};
  for (uint8_t i = 1; i <= 9; i++) {
    const char* a = names[i];
    const char* b = w;
    bool same = true;
    while (*a || *b) {
      char x = *b;
      if (x >= 'a' && x <= 'z') x -= 32;
      if (*a != x) { same = false; break; }
      a++; b++;
    }
    if (same) return i;
  }
  return 0;
}

static inline bool skIsCritical(uint8_t c) {
  return c == SK_MAYDAY || c == SK_MEDIC || c == SK_FIRE || c == SK_HELP || c == SK_SOS || c == SK_FALL;
}

struct SkInfo {
  uint8_t  type;      // SK_DATA / SK_ACK / SK_TEXT
  uint8_t  src;       // sender (for ACK: the node that sent the ACK)
  uint8_t  acked;     // ACK only: which node's packet is acknowledged
  uint32_t ctr;
  uint8_t  code, arg; // DATA only
  char     text[SK_MAX_TEXT + 1];  // TEXT only (0-terminated)
  uint8_t  textLen;
};

class SkCrypto {
 public:
  bool begin(const uint8_t key[16]) {
    mbedtls_gcm_init(&ctx_);
    return mbedtls_gcm_setkey(&ctx_, MBEDTLS_CIPHER_ID_AES, key, 128) == 0;
  }

  static void nonce(uint8_t out[12], uint8_t type, uint8_t src, uint32_t ctr, uint8_t extra) {
    memset(out, 0, 12);
    out[0] = type; out[1] = src;
    out[2] = (uint8_t)(ctr >> 24); out[3] = (uint8_t)(ctr >> 16);
    out[4] = (uint8_t)(ctr >> 8);  out[5] = (uint8_t)ctr;
    out[6] = extra;
  }

  // returns packet length (24) or 0 on error
  size_t buildData(uint8_t src, uint32_t ctr, uint8_t code, uint8_t arg, uint8_t* out) {
    uint8_t hdr[SK_DATA_HDR] = {SK_DATA, src, (uint8_t)(ctr >> 24), (uint8_t)(ctr >> 16), (uint8_t)(ctr >> 8), (uint8_t)ctr};
    uint8_t pt[2] = {code, arg};
    uint8_t iv[12];
    nonce(iv, SK_DATA, src, ctr, 0);
    memcpy(out, hdr, SK_DATA_HDR);
    if (mbedtls_gcm_crypt_and_tag(&ctx_, MBEDTLS_GCM_ENCRYPT, 2, iv, 12, hdr, SK_DATA_HDR, pt,
                                  out + SK_DATA_HDR, SK_TAG, out + SK_DATA_HDR + 2) != 0) return 0;
    return SK_DATA_HDR + 2 + SK_TAG;
  }

  size_t buildText(uint8_t src, uint32_t ctr, const char* text, size_t n, uint8_t* out) {
    if (n > SK_MAX_TEXT) n = SK_MAX_TEXT;
    uint8_t hdr[SK_DATA_HDR] = {SK_TEXT, src, (uint8_t)(ctr >> 24), (uint8_t)(ctr >> 16), (uint8_t)(ctr >> 8), (uint8_t)ctr};
    uint8_t iv[12];
    uint8_t dummy = 0;
    nonce(iv, SK_TEXT, src, ctr, 0);
    memcpy(out, hdr, SK_DATA_HDR);
    if (mbedtls_gcm_crypt_and_tag(&ctx_, MBEDTLS_GCM_ENCRYPT, n, iv, 12, hdr, SK_DATA_HDR,
                                  n ? (const uint8_t*)text : &dummy,
                                  out + SK_DATA_HDR, SK_TAG, out + SK_DATA_HDR + n) != 0) return 0;
    return SK_DATA_HDR + n + SK_TAG;
  }

  size_t buildAck(uint8_t acker, uint8_t ackedSrc, uint32_t ctr, uint8_t* out) {
    uint8_t hdr[SK_ACK_HDR] = {SK_ACK, acker, ackedSrc, (uint8_t)(ctr >> 24), (uint8_t)(ctr >> 16), (uint8_t)(ctr >> 8), (uint8_t)ctr};
    uint8_t iv[12];
    uint8_t dummy = 0, dummy2 = 0;
    nonce(iv, SK_ACK, acker, ctr, ackedSrc);
    memcpy(out, hdr, SK_ACK_HDR);
    if (mbedtls_gcm_crypt_and_tag(&ctx_, MBEDTLS_GCM_ENCRYPT, 0, iv, 12, hdr, SK_ACK_HDR, &dummy,
                                  &dummy2, SK_TAG, out + SK_ACK_HDR) != 0) return 0;
    return SK_ACK_HDR + SK_TAG;
  }

  // returns true if the packet is authentic and well formed
  bool open(const uint8_t* p, size_t n, SkInfo& o) {
    memset(&o, 0, sizeof(o));
    if (n < 1 + SK_TAG) return false;
    uint8_t iv[12];
    uint8_t dummy = 0;
    if (p[0] == SK_DATA && n == SK_DATA_HDR + 2 + SK_TAG) {
      o.type = SK_DATA; o.src = p[1]; o.ctr = rd32(p + 2);
      nonce(iv, SK_DATA, o.src, o.ctr, 0);
      uint8_t pt[2];
      if (mbedtls_gcm_auth_decrypt(&ctx_, 2, iv, 12, p, SK_DATA_HDR, p + SK_DATA_HDR + 2, SK_TAG,
                                   p + SK_DATA_HDR, pt) != 0) return false;
      o.code = pt[0]; o.arg = pt[1];
      return true;
    }
    if (p[0] == SK_TEXT && n >= SK_DATA_HDR + SK_TAG && n <= SK_MAX_PACKET) {
      size_t tl = n - SK_DATA_HDR - SK_TAG;
      o.type = SK_TEXT; o.src = p[1]; o.ctr = rd32(p + 2);
      nonce(iv, SK_TEXT, o.src, o.ctr, 0);
      uint8_t pt[SK_MAX_TEXT + 1];
      if (mbedtls_gcm_auth_decrypt(&ctx_, tl, iv, 12, p, SK_DATA_HDR, p + SK_DATA_HDR + tl, SK_TAG,
                                   tl ? p + SK_DATA_HDR : &dummy, tl ? pt : &dummy) != 0) return false;
      memcpy(o.text, pt, tl);
      o.text[tl] = 0; o.textLen = (uint8_t)tl;
      return true;
    }
    if (p[0] == SK_ACK && n == SK_ACK_HDR + SK_TAG) {
      o.type = SK_ACK; o.src = p[1]; o.acked = p[2]; o.ctr = rd32(p + 3);
      nonce(iv, SK_ACK, o.src, o.ctr, o.acked);
      uint8_t d2 = 0;
      if (mbedtls_gcm_auth_decrypt(&ctx_, 0, iv, 12, p, SK_ACK_HDR, p + SK_ACK_HDR, SK_TAG, &dummy, &d2) != 0) return false;
      return true;
    }
    return false;
  }

 private:
  static uint32_t rd32(const uint8_t* b) {
    return ((uint32_t)b[0] << 24) | ((uint32_t)b[1] << 16) | ((uint32_t)b[2] << 8) | b[3];
  }
  mbedtls_gcm_context ctx_;
};

// LoRa time on air in ms (Semtech formula, same as airtime() in lora.py). CR 4/5, explicit header, CRC on.
static inline uint32_t skAirtimeMs(size_t payload, int sf = 9, float bw = 125000.0f, int preamble = 8) {
  float tsym = (float)(1 << sf) / bw;
  int de = (sf >= 11 && bw == 125000.0f) ? 1 : 0;
  float num = 8.0f * payload - 4.0f * sf + 28.0f + 16.0f;
  float d = 4.0f * (sf - 2 * de);
  int blocks = (int)(num / d);
  if (blocks * d < num) blocks++;
  if (blocks < 0) blocks = 0;
  float npay = 8 + blocks * 5;
  return (uint32_t)(((preamble + 4.25f) * tsym + npay * tsym) * 1000.0f + 0.5f);
}
