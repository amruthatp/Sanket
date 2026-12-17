"""Enhance a wav file with the trained model:  python enhance_file.py noisy.wav out.wav [contact.wav]"""
import sys

import numpy as np

from sanket.data import _read_audio
from sanket.enhancer import Enhancer
from sanket.dsp import SR, si_snr_db


def main():
    if len(sys.argv) < 3:
        sys.exit("usage: python enhance_file.py noisy.wav out.wav [contact.wav]")
    import soundfile as sf
    x = _read_audio(sys.argv[1])
    c = _read_audio(sys.argv[3]) if len(sys.argv) > 3 else None
    en = Enhancer()
    y = en.enhance(x, c)
    sf.write(sys.argv[2], y, SR)
    t = np.array(en.times) * 1000
    print(f"saved {sys.argv[2]}; model {en.path.name}; median {np.median(t):.3f} ms/frame (frame = 16 ms)")


if __name__ == "__main__":
    main()
