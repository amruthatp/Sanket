"""Torch versions of STFT / iSTFT (identical framing to dsp.py) and the training losses."""
import torch
import torch.nn.functional as F

from .dsp import NFFT, HOP, WIN, n_frames

_W = torch.from_numpy(WIN)


def stft_t(x):
    """x: (B, N) -> complex (B, T, 257)"""
    n = x.shape[1]
    nfr = n_frames(n)
    p = F.pad(x, (HOP, nfr * HOP - n))
    s = torch.stft(p, NFFT, HOP, window=_W, center=False, return_complex=True)  # (B, 257, T)
    return s.transpose(1, 2)


def istft_t(spec, n):
    """spec: complex (B, T, 257) -> (B, n)"""
    b, t, _ = spec.shape
    fr = torch.fft.irfft(spec, n=NFFT, dim=2) * _W          # (B, T, 512)
    p = (t + 1) * HOP
    out = F.fold(fr.transpose(1, 2), output_size=(1, p), kernel_size=(1, NFFT), stride=(1, HOP))
    return out.reshape(b, p)[:, HOP:HOP + n]


def _mag(z):
    r = torch.view_as_real(z)
    return torch.sqrt((r ** 2).sum(-1) + 1e-10)


def mrstft_loss(est, ref):
    loss = 0.0
    for n in (256, 512, 1024):
        w = torch.hann_window(n)
        e = _mag(torch.stft(est, n, n // 4, window=w, return_complex=True))
        r = _mag(torch.stft(ref, n, n // 4, window=w, return_complex=True))
        sc = torch.norm(r - e, p="fro") / (torch.norm(r, p="fro") + 1e-8)
        lm = F.l1_loss(torch.log(e + 1e-5), torch.log(r + 1e-5))
        loss = loss + sc + lm
    return loss / 3.0


def si_snr_t(est, ref):
    est = est - est.mean(dim=1, keepdim=True)
    ref = ref - ref.mean(dim=1, keepdim=True)
    s = (est * ref).sum(1, keepdim=True) / ((ref * ref).sum(1, keepdim=True) + 1e-8) * ref
    e = est - s
    return 10 * torch.log10((s * s).sum(1) / ((e * e).sum(1) + 1e-8) + 1e-8)
