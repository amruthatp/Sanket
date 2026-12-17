import numpy as np
import soundfile as sf
from scipy.signal import resample_poly
from math import gcd

from sanket.dsp import stoi_score, pesq_score, si_snr_db

# Audio files
files = {
    "Noisy": "kiranvoice_buzzw.wav",
    "Enhanced": "enhanced_new.wav",
    "Postfilter 0.1": "postfiltered_0.1.wav",
    "Postfilter 0.2": "postfiltered_0.2.wav",
    "Postfilter 0.3": "postfiltered_0.3.wav"
}

# Read original audio
reference, sr = sf.read("kiranvoice_buzzw.wav", dtype="float32")

if reference.ndim > 1:
    reference = reference.mean(axis=1)

print("Sample rate:", sr)
print("\nVOICE QUALITY RESULTS\n")

for name, filename in files.items():

    audio, audio_sr = sf.read(filename, dtype="float32")

    if audio.ndim > 1:
        audio = audio.mean(axis=1)

    if audio_sr != sr:
        g = gcd(audio_sr, sr)
        audio = resample_poly(audio, sr // g, audio_sr // g)

    n = min(len(reference), len(audio))
    ref = reference[:n]
    est = audio[:n]

    stoi = stoi_score(ref, est)
    si_snr = si_snr_db(ref, est)

    try:
        pesq = pesq_score(ref, est)
    except Exception:
        pesq = float("nan")

    print(f"{name}")
    print(f"  STOI:   {stoi:.4f}")
    print(f"  SI-SNR: {si_snr:.2f} dB")
    print(f"  PESQ:   {pesq:.3f}")
    print("-" * 35)