// Host-side test of sanket_packets.h  (PC only, not for the ESP32)
// usage:  packet_test build            -> prints test packets as hex
//         packet_test open <hex>       -> opens one packet and prints what it contains
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "../sanket_aegis_node/sanket_packets.h"

static const uint8_t KEY[16] = {0x00,0x11,0x22,0x33,0x44,0x55,0x66,0x77,0x88,0x99,0xaa,0xbb,0xcc,0xdd,0xee,0xff};

static void hex(const char* label, const uint8_t* b, size_t n) {
  printf("%s ", label);
  for (size_t i = 0; i < n; i++) printf("%02x", b[i]);
  printf("\n");
}

int main(int argc, char** argv) {
  SkCrypto sk;
  if (!sk.begin(KEY)) { printf("key error\n"); return 1; }
  uint8_t buf[SK_MAX_PACKET];
  if (argc >= 2 && !strcmp(argv[1], "build")) {
    size_t n;
    n = sk.buildData(1, 5, SK_HELP, 0, buf);      hex("DATA", buf, n);
    n = sk.buildData(2, 70000, SK_FALL, 3, buf);  hex("DATA2", buf, n);
    n = sk.buildAck(2, 1, 5, buf);                hex("ACK", buf, n);
    n = sk.buildText(1, 9, "Hello Node B", 12, buf); hex("TEXT", buf, n);
    return 0;
  }
  if (argc >= 3 && !strcmp(argv[1], "open")) {
    uint8_t p[SK_MAX_PACKET + 8];
    size_t n = strlen(argv[2]) / 2;
    if (n > sizeof(p)) { printf("too long\n"); return 1; }
    for (size_t i = 0; i < n; i++) { unsigned v; sscanf(argv[2] + 2 * i, "%2x", &v); p[i] = (uint8_t)v; }
    SkInfo o;
    if (!sk.open(p, n, o)) { printf("REJECT\n"); return 0; }
    if (o.type == SK_DATA) printf("DATA src=%u ctr=%u code=%u arg=%u\n", o.src, o.ctr, o.code, o.arg);
    if (o.type == SK_ACK)  printf("ACK src=%u acked=%u ctr=%u\n", o.src, o.acked, o.ctr);
    if (o.type == SK_TEXT) printf("TEXT src=%u ctr=%u text=%s\n", o.src, o.ctr, o.text);
    return 0;
  }
  printf("airtime24=%u ms airtime23=%u ms airtime58=%u ms\n", skAirtimeMs(24), skAirtimeMs(23), skAirtimeMs(58));
  return 0;
}
