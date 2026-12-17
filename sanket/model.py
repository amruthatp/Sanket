"""Causal complex-mask enhancement network (frame-by-frame, GRU state carried over time).

Input  : x (B, T, 4, 257)  = [noisy_re, noisy_im, contact_re, contact_im]
Output : mask (B, T, 2, 257) bounded complex mask, new GRU state
"""
import torch
import torch.nn as nn

from .dsp import NBINS, HIDDEN, LAYERS

MASK_MAX = 2.0
CH = 16


class SanketNet(nn.Module):
    def __init__(self, hidden=HIDDEN, ch=CH, layers=LAYERS):
        super().__init__()
        self.hidden, self.layers = hidden, layers
        # convolutional encoder over the frequency axis only (causal in time)
        self.enc = nn.Sequential(nn.Conv1d(4, ch, 5, stride=2, padding=2), nn.PReLU(ch))
        fdim = (NBINS + 2 * 2 - 5) // 2 + 1  # 129
        self.proj = nn.Sequential(nn.Linear(ch * fdim, hidden), nn.PReLU())
        self.gru = nn.GRU(hidden, hidden, num_layers=layers, batch_first=True)
        self.dec = nn.Sequential(nn.Linear(hidden, 256), nn.PReLU(), nn.Linear(256, 2 * NBINS))
        with torch.no_grad():  # start close to "pass-through" (mask ~ 1 + 0j)
            self.dec[-1].bias.zero_()
            self.dec[-1].bias[:NBINS] = 0.5

    @staticmethod
    def _compress(x):
        out = []
        for i in (0, 2):
            r = x[:, :, i:i + 2]
            mag = torch.sqrt((r * r).sum(2, keepdim=True) + 1e-8)
            out.append(r * torch.pow(mag + 1e-3, -0.7))   # magnitude -> mag**0.3, phase kept
        return torch.cat(out, 2)

    def forward(self, x, h=None):
        b, t, _, f = x.shape
        z = self._compress(x).reshape(b * t, 4, f)
        z = self.enc(z).reshape(b, t, -1)
        z = self.proj(z)
        z, h = self.gru(z, h)
        m = self.dec(z).reshape(b, t, 2, f)
        return MASK_MAX * torch.tanh(m), h


def apply_mask_t(y, m):
    """y: complex (B,T,F); m: (B,T,2,F) -> complex enhanced spectrum."""
    yr, yi = y.real, y.imag
    mr, mi = m[:, :, 0], m[:, :, 1]
    return torch.complex(yr * mr - yi * mi, yr * mi + yi * mr)
