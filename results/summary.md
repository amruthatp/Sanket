# SANKET evaluation

### Mean over all conditions

| method | snr | si_snr | stoi | pesq |
|---|---|---|---|---|
| noisy | 5.000 | 4.997 | 0.706 | nan |
| spec_sub | 6.337 | 6.169 | 0.709 | nan |
| wiener | 6.767 | 6.498 | 0.708 | nan |
| nlms | 5.538 | 4.708 | 0.670 | nan |
| sanket | 16.029 | 15.817 | 0.761 | nan |
| sanket_nocontact | 14.482 | 14.388 | 0.700 | nan |

### By input SNR (dB)

| snr_in | noisy snr | noisy si_snr | noisy stoi | noisy pesq | spec_sub snr | spec_sub si_snr | spec_sub stoi | spec_sub pesq | wiener snr | wiener si_snr | wiener stoi | wiener pesq | nlms snr | nlms si_snr | nlms stoi | nlms pesq | sanket snr | sanket si_snr | sanket stoi | sanket pesq | sanket_nocontact snr | sanket_nocontact si_snr | sanket_nocontact stoi | sanket_nocontact pesq |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| -5 | -5.00 | -5.00 | 0.55 | nan | -3.59 | -3.97 | 0.56 | nan | -3.07 | -3.69 | 0.56 | nan | 2.99 | 2.27 | 0.64 | nan | 10.29 | 9.57 | 0.65 | nan | 8.72 | 7.60 | 0.54 | nan |
| 0 | -0.00 | -0.02 | 0.62 | nan | 1.42 | 1.20 | 0.63 | nan | 1.95 | 1.60 | 0.63 | nan | 5.54 | 3.97 | 0.64 | nan | 13.43 | 13.10 | 0.69 | nan | 11.81 | 11.44 | 0.62 | nan |
| 5 | 5.00 | 5.00 | 0.72 | nan | 6.32 | 6.20 | 0.72 | nan | 6.74 | 6.55 | 0.72 | nan | 3.83 | 2.78 | 0.65 | nan | 15.76 | 15.63 | 0.77 | nan | 14.13 | 14.11 | 0.71 | nan |
| 10 | 10.00 | 10.01 | 0.80 | nan | 11.26 | 11.18 | 0.80 | nan | 11.63 | 11.52 | 0.79 | nan | 6.40 | 5.87 | 0.70 | nan | 18.88 | 18.87 | 0.83 | nan | 17.23 | 17.63 | 0.79 | nan |
| 15 | 15.00 | 15.00 | 0.84 | nan | 16.28 | 16.23 | 0.84 | nan | 16.57 | 16.51 | 0.84 | nan | 8.93 | 8.65 | 0.72 | nan | 21.79 | 21.92 | 0.86 | nan | 20.53 | 21.16 | 0.84 | nan |

### By noise type

| kind | noisy snr | noisy si_snr | noisy stoi | noisy pesq | spec_sub snr | spec_sub si_snr | spec_sub stoi | spec_sub pesq | wiener snr | wiener si_snr | wiener stoi | wiener pesq | nlms snr | nlms si_snr | nlms stoi | nlms pesq | sanket snr | sanket si_snr | sanket stoi | sanket pesq | sanket_nocontact snr | sanket_nocontact si_snr | sanket_nocontact stoi | sanket_nocontact pesq |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| engine | 5.00 | 5.02 | 0.85 | nan | 10.78 | 10.52 | 0.88 | nan | 11.92 | 11.54 | 0.89 | nan | 9.41 | 9.07 | 0.80 | nan | 13.45 | 13.16 | 0.84 | nan | 12.23 | 12.00 | 0.76 | nan |
| siren | 5.00 | 5.00 | 0.59 | nan | 5.01 | 4.95 | 0.58 | nan | 5.00 | 4.91 | 0.58 | nan | 11.66 | 11.84 | 0.67 | nan | 15.43 | 15.31 | 0.65 | nan | 15.15 | 15.07 | 0.64 | nan |
| machinery | 5.00 | 5.00 | 0.57 | nan | 5.65 | 5.52 | 0.56 | nan | 6.11 | 5.89 | 0.56 | nan | 6.55 | 5.76 | 0.54 | nan | 18.42 | 18.41 | 0.68 | nan | 16.53 | 16.92 | 0.64 | nan |
| blast | 5.00 | 5.02 | 0.63 | nan | 5.03 | 4.98 | 0.62 | nan | 5.03 | 4.93 | 0.62 | nan | -7.05 | -10.18 | 0.49 | nan | 16.91 | 16.86 | 0.77 | nan | 15.55 | 15.77 | 0.75 | nan |
| wind | 5.00 | 5.04 | 0.72 | nan | 7.11 | 6.81 | 0.74 | nan | 8.07 | 7.55 | 0.74 | nan | 12.03 | 11.86 | 0.77 | nan | 10.53 | 9.92 | 0.74 | nan | 9.40 | 8.56 | 0.66 | nan |
| alarm | 5.00 | 5.00 | 0.81 | nan | 5.22 | 5.16 | 0.81 | nan | 5.42 | 5.31 | 0.80 | nan | 3.92 | 2.98 | 0.71 | nan | 27.64 | 27.81 | 0.85 | nan | 25.76 | 26.87 | 0.84 | nan |
| babble | 5.00 | 4.91 | 0.77 | nan | 5.57 | 5.25 | 0.76 | nan | 5.82 | 5.35 | 0.76 | nan | 2.24 | 1.63 | 0.70 | nan | 9.83 | 9.24 | 0.80 | nan | 6.75 | 5.52 | 0.61 | nan |

### Latency (ONNX Runtime, 1 thread)

per-frame compute: median 0.083 ms, p99 0.283 ms, frame period 16 ms -> real-time factor 0.005. Algorithmic delay = one 16 ms hop.

### Design targets (SANKET, mean)

- input -5 dB: output SNR 10.3 dB (target > 15), STOI 0.649 (target > 0.85), PESQ nan (target > 2.5)
- input +0 dB: output SNR 13.4 dB (target > 15), STOI 0.693 (target > 0.85), PESQ nan (target > 2.5)
- input +5 dB: output SNR 15.8 dB (target > 15), STOI 0.769 (target > 0.85), PESQ nan (target > 2.5)
- input +10 dB: output SNR 18.9 dB (target > 15), STOI 0.835 (target > 0.85), PESQ nan (target > 2.5)
- input +15 dB: output SNR 21.8 dB (target > 15), STOI 0.861 (target > 0.85), PESQ nan (target > 2.5)
