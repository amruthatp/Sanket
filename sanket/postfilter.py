import numpy as np
from scipy.signal import butter, sosfilt


class PostFilter:
    def __init__(self, sr=16000, mix=0.15, hp=80, gain=2.0):
        self.mix = mix
        self.gain = gain
        self.sos = butter(2, hp, 'high', fs=sr, output='sos')
        self.zi = np.zeros((self.sos.shape[0], 2))

    def __call__(self, enhanced, noisy):
        y = (1 - self.mix) * enhanced + self.mix * noisy

        y, self.zi = sosfilt(self.sos, y, zi=self.zi)

        y = y * self.gain

        return np.clip(y, -1, 1)