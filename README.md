# SANKET software — noise-robust speech + encrypted LoRa fallback

Runs entirely on a normal laptop CPU. No GPU, no LLM, no internet needed after installing packages.
The neural model has ~0.65 M parameters (a few MB). Training is capped by a time budget.

## What it does (one paragraph)
A small causal neural network (conv encoder + 2-layer GRU + bounded complex mask) removes noise from
16 kHz speech frame by frame (32 ms window, 16 ms hop). It is exported to ONNX with INT8 quantisation
and runs in real time on the CPU. A link manager watches Wi-Fi/UDP packet loss (GOOD/WEAK/LOST). When
the link is bad, or an emergency keyword / fall is detected, a short code goes over a simulated LoRa
channel using AES-128-GCM, counters, replay rejection, ACK, max 4 retries and a 1 % airtime budget.
Everything is scored against spectral subtraction, Wiener and NLMS on one fixed test set.

## Steps (Windows / Mac / Linux)
1. Python 3.10, 3.11 or 3.12. Open a terminal in this folder (`sanket/`).
   `python -m venv venv`  then activate: Windows `venv\Scripts\activate`, Mac/Linux `source venv/bin/activate`
2. `pip install torch --index-url https://download.pytorch.org/whl/cpu`
3. `pip install -r requirements.txt`   (optional: `pip install pesq`; if it fails, ignore it and use `--no-pesq`)
4. `python selftest.py`        every line must be PASS (about 1 minute)
5. `python -m sanket.train --minutes 25`     (prints validation SI-SNR every ~250 steps)
6. `python -m sanket.export_onnx`            (makes models/sanket_fp32.onnx and sanket_int8.onnx and checks them)
7. `python -m sanket.evaluate`               (add `--no-pesq` if pesq is not installed) -> results/summary.md, metrics.png
8. Demo on a file: `python enhance_file.py noisy.wav out.wav`
9. Live demo: `python demo_live.py --list` then `python demo_live.py --seconds 20 --save out.wav` (headphones if you use --play)
10. Keywords (optional, ~15 min): `python -m sanket.kws record --n 30` then `python -m sanket.kws train`;
    demo_live.py then sends recognised words through the encrypted LoRa simulation.

## Better results with real audio (optional)
Put speech files in `data/clean/` (e.g. LibriSpeech wav/flac) and noise files in `data/noise/` (e.g. ESC-50).
Training mixes them in automatically. The test set stays synthetic and fixed so results are reproducible.

## Files
- sanket/dsp.py        STFT, metrics (SNR, SI-SNR, STOI, PESQ), spectral subtraction, Wiener, NLMS, log-mel
- sanket/data.py       synthetic speech, 7 noise types (engine, siren, machinery, blast, wind, alarm, babble), contact/reference mic simulation, fixed test set
- sanket/model.py, tdsp.py, train.py, export_onnx.py, enhancer.py   the neural enhancer
- sanket/lora.py       AES-128-GCM, nonce counters, replay protection, ACK/retry, SX1276 airtime, 1 % duty cycle
- sanket/link.py       sequence-numbered UDP voice, GOOD/WEAK/LOST link manager
- sanket/fall.py       fall detector with cancel window
- sanket/kws.py        8-word keyword spotter (MAYDAY MEDIC FIRE HELP STATUS OK CANCEL SOS)

## Honest limits (say these in your viva)
- Training/test speech is synthetic unless you add real audio, so numbers show the pipeline works, not field performance.
- The contact mic and the reference mic are simulated in training and evaluation.
- LoRa and Wi-Fi are simulated here; the ESP32 firmware is not part of this package.
- PESQ is wide-band PESQ. Design targets (SNR > 15 dB, STOI > 0.85, PESQ > 2.5) may not be met at low input SNR; report what you measure.
