from sanket.lora import SecureNode, LoraChannel, send_reliable, CODES

key = bytes.fromhex("00112233445566778899aabbccddeeff")

device_a = SecureNode(1, key)
device_b = SecureNode(2, key)

print("\n===== SANKET TWO-WAY COMMUNICATION TEST =====")

print("\nDEVICE A -> DEVICE B")
result1 = send_reliable(
    device_a,
    device_b,
    CODES["HELP"],
    uplink=LoraChannel(loss=0.0),
    downlink=LoraChannel(loss=0.0)
)
print("Message: HELP")
print("Result:", result1)

print("\nDEVICE B -> DEVICE A")
result2 = send_reliable(
    device_b,
    device_a,
    CODES["OK"],
    uplink=LoraChannel(loss=0.0),
    downlink=LoraChannel(loss=0.0)
)
print("Message: OK")
print("Result:", result2)

print("\n===== FINAL RESULTS =====")
print("A -> B:", "PASS" if result1["delivered"] and result1["acked"] else "FAIL")
print("B -> A:", "PASS" if result2["delivered"] and result2["acked"] else "FAIL")
