import numpy as np
import soundfile as sf

files = {
    "Noisy": "kiranvoice_buzzw.wav",
    "Enhanced": "enhanced_new.wav",
    "Postfilter 0.1": "postfiltered_0.1.wav",
    "Postfilter 0.2": "postfiltered_0.2.wav",
    "Postfilter 0.3": "postfiltered_0.3.wav"
}
print("\nSANKET AUDIO COMPARISON")
print("-" * 65)

for name, filename in files.items():

    audio, sr = sf.read(filename, dtype="float32")

    if audio.ndim > 1:
        audio = audio.mean(axis=1)

    rms = np.sqrt(np.mean(audio ** 2))
    peak = np.max(np.abs(audio))
    clipping = np.mean(np.abs(audio) >= 0.999) * 100

    print(f"\n{name}")
    print(f"RMS: {rms:.5f}")
    print(f"Peak: {peak:.5f}")
    print(f"Clipping: {clipping:.3f}%")

print("\nComparison completed.")