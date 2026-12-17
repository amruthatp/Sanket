"""Convert the downloaded raw datasets into training files: 16 kHz mono 16-bit wav in data/clean (speech) and data/noise.

    python prepare_data.py                       # uses everything found under raw_data/
    python prepare_data.py --max-speech 3000 --max-noise 3000
    python prepare_data.py --extra-speech D:\\my_voice_recordings   # your own recordings are welcome (record on the INMP441 path if you can)
    python prepare_data.py --extra-noise  D:\\my_noise_recordings
    python prepare_data.py --clear               # delete previously prepared files first

Old files in data/clean and data/noise are kept unless you use --clear (the keyword data in data/kws is never touched).
"""
import argparse
import hashlib
import shutil
from pathlib import Path

import numpy as np
from scipy.io import wavfile

from sanket.data import _read_audio, _rms
from sanket.dsp import SR

ROOT = Path(__file__).resolve().parent
RAW = ROOT / "raw_data"
OUT_CLEAN, OUT_NOISE = ROOT / "data" / "clean", ROOT / "data" / "noise"
AUDIO = (".wav", ".flac", ".ogg", ".mp3")
# ESC-50 classes that are human voice sounds: not noise for a speech enhancer (20 crying baby, 21 sneezing, 24 coughing, 26 laughing)
ESC_SKIP = {20, 21, 24, 26}


def files_under(folder):
    return sorted(p for p in folder.rglob("*") if p.suffix.lower() in AUDIO and not p.name.startswith("."))


def write(path, x):
    path.parent.mkdir(parents=True, exist_ok=True)
    x = np.clip(x, -1, 1)
    wavfile.write(str(path), SR, (x * 32767).astype(np.int16))


def tag(p):
    return hashlib.md5(str(p).encode()).hexdigest()[:8]


def keep_noise(p):
    parts = [s.lower() for s in p.parts]
    n = p.name
    if "esc-50-master" in " ".join(parts) or "esc50" in " ".join(parts):
        try:
            if int(n.rsplit("-", 1)[-1].split(".")[0]) in ESC_SKIP:
                return False
        except ValueError:
            pass
    if "urbansound8k" in " ".join(parts):
        try:
            if int(n.split("-")[1]) == 2:       # children_playing contains voices
                return False
        except (ValueError, IndexError):
            pass
    if "demand" in " ".join(parts) and p.stem != "ch01":   # DEMAND has 16 microphones per recording: one is enough
        return False
    return True


def convert_speech(paths, limit, rng, maxlen=12.0):
    if len(paths) > limit:
        paths = [paths[i] for i in rng.permutation(len(paths))[:limit]]
    n = 0
    for p in paths:
        try:
            x = _read_audio(p)
        except Exception as e:
            print("  skip", p.name, e)
            continue
        if len(x) < 1.5 * SR or _rms(x) < 1e-3:
            continue
        x = x[: int(maxlen * SR)]
        write(OUT_CLEAN / f"{p.parent.name}_{p.stem}_{tag(p)}.wav", x / (np.max(np.abs(x)) + 1e-9) * 0.9)
        n += 1
    return n


def convert_noise(paths, limit, rng, seg=10.0, per_file=8):
    if len(paths) > limit:
        paths = [paths[i] for i in rng.permutation(len(paths))[:limit]]
    n = 0
    for p in paths:
        try:
            x = _read_audio(p)
        except Exception as e:
            print("  skip", p.name, e)
            continue
        L = int(seg * SR)
        if len(x) < SR:
            continue
        starts = [0] if len(x) <= L else sorted(rng.integers(0, len(x) - L, size=min(per_file, max(1, len(x) // L))).tolist())
        for k, s in enumerate(starts):
            c = x[s:s + L]
            if _rms(c) < 1e-4:
                continue
            c = c / (np.max(np.abs(c)) + 1e-9) * 0.9
            write(OUT_NOISE / f"{p.parent.name}_{p.stem}_{tag(p)}_{k}.wav", c)
            n += 1
    return n


def hours(folder):
    tot = 0
    for p in folder.glob("*.wav"):
        try:
            sr, x = wavfile.read(str(p))
            tot += len(x) / sr
        except Exception:
            pass
    return tot / 3600


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--max-speech", type=int, default=4000, help="max speech files (random sample across speakers)")
    ap.add_argument("--max-noise", type=int, default=4000, help="max noise source files")
    ap.add_argument("--extra-speech", action="append", default=[], help="folder with your own speech recordings")
    ap.add_argument("--extra-noise", action="append", default=[], help="folder with your own noise recordings")
    ap.add_argument("--kaggle-speech", action="append", default=[], help="folder name under raw_data/noise/ to treat as SPEECH instead")
    ap.add_argument("--clear", action="store_true")
    a = ap.parse_args()
    rng = np.random.default_rng(1)

    if a.clear:
        for d in (OUT_CLEAN, OUT_NOISE):
            if d.exists():
                shutil.rmtree(d)
    OUT_CLEAN.mkdir(parents=True, exist_ok=True)
    OUT_NOISE.mkdir(parents=True, exist_ok=True)

    speech = files_under(RAW / "speech") if (RAW / "speech").exists() else []
    noise = [p for p in files_under(RAW / "noise") if keep_noise(p)] if (RAW / "noise").exists() else []
    for k in a.kaggle_speech:
        moved = [p for p in noise if k in str(p)]
        speech += moved
        noise = [p for p in noise if p not in moved]
    for d in a.extra_speech:
        speech += files_under(Path(d))
    for d in a.extra_noise:
        noise += files_under(Path(d))
    print(f"found {len(speech)} speech files, {len(noise)} noise files")
    if not speech and not noise:
        print("nothing found in raw_data/. Run  python get_datasets.py  first (or use --extra-speech / --extra-noise).")
        return
    ns = convert_speech(speech, a.max_speech, rng) if speech else 0
    nn = convert_noise(noise, a.max_noise, rng) if noise else 0
    print(f"written: {ns} speech files, {nn} noise segments")
    hc, hn = hours(OUT_CLEAN), hours(OUT_NOISE)
    print(f"data/clean: {len(list(OUT_CLEAN.glob('*.wav')))} files, {hc:.1f} h      data/noise: {len(list(OUT_NOISE.glob('*.wav')))} files, {hn:.1f} h")
    if hc < 0.5:
        print("WARNING: less than 0.5 h of speech - training will rely on synthetic speech for variety")
    print("next:  python -m sanket.train --minutes 60 --contact-drop 1.0")


if __name__ == "__main__":
    main()
