import numpy as np
import soundfile as sf
from scipy.signal import resample_poly
from math import gcd
from sanket.postfilter import PostFilter

# Read original noisy audio
noisy, sr = sf.read("kiranvoice_buzzw.wav", dtype="float32")

# Read enhanced audio
enh, sr2 = sf.read("enhanced_new.wav", dtype="float32")

# Convert stereo to mono
if noisy.ndim > 1:
    noisy = noisy.mean(axis=1)

if enh.ndim > 1:
    enh = enh.mean(axis=1)

# Resample noisy audio to match enhanced audio
if sr != sr2:
    g = gcd(sr, sr2)
    noisy = resample_poly(noisy, sr2 // g, sr // g)
    print(f"Resampled noisy audio: {sr} Hz -> {sr2} Hz")

# Match audio lengths
n = min(len(noisy), len(enh))
noisy = noisy[:n]
enh = enh[:n]

# Test different mixing values
for mix in (0.1, 0.2, 0.3):

    post = PostFilter(sr=sr2, mix=mix, gain=3.0)

    # Apply post-filter
    output = post(enh, noisy)

    filename = f"postfiltered_{mix}.wav"

    sf.write(filename, output, sr2)

    print("Saved:", filename)

print("\nPost-filter testing completed successfully!")