"""Evaluate every method on the same fixed test set (7 noise types x 5 SNRs).

  python -m sanket.evaluate            (add --no-pesq if the pesq package is not installed)
Writes results/results.csv, results/summary.md and results/metrics.png
"""
import argparse
import csv
import time
from collections import defaultdict

import numpy as np

from . import dsp
from .data import make_test_set, NOISE_TYPES, TEST_SNRS
from .paths import RESULTS

METRICS = ["snr", "si_snr", "stoi", "pesq"]


def metrics(clean, est, use_pesq):
    return dict(snr=dsp.snr_db(clean, est), si_snr=dsp.si_snr_db(clean, est),
                stoi=dsp.stoi_score(clean, est),
                pesq=dsp.pesq_score(clean, est) if use_pesq else float("nan"))


def mean(v):
    v = [x for x in v if not np.isnan(x)]
    return float(np.mean(v)) if v else float("nan")


def table(rows, key, methods, keys, title):
    out = [f"### {title}", "", "| " + key + " | " + " | ".join(f"{m} {mt}" for m in methods for mt in METRICS) + " |",
           "|" + "---|" * (1 + len(methods) * len(METRICS))]
    for k in keys:
        cells = []
        for m in methods:
            for mt in METRICS:
                cells.append(f"{mean([r[mt] for r in rows if r['method'] == m and r[key] == k]):.2f}")
        out.append(f"| {k} | " + " | ".join(cells) + " |")
    return "\n".join(out) + "\n"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--n-per", type=int, default=3)
    ap.add_argument("--dur", type=float, default=4.0)
    ap.add_argument("--model", default=None)
    ap.add_argument("--fp32", action="store_true", help="use fp32 ONNX instead of INT8")
    ap.add_argument("--no-pesq", action="store_true")
    a = ap.parse_args()

    test = make_test_set(a.n_per, a.dur)
    print(f"test set: {len(test)} clips ({len(NOISE_TYPES)} noise types x {len(TEST_SNRS)} SNRs x {a.n_per})")

    methods = {
        "noisy": lambda e: e["noisy"],
        "spec_sub": lambda e: dsp.spectral_subtraction(e["noisy"]),
        "wiener": lambda e: dsp.wiener(e["noisy"]),
        "nlms": lambda e: dsp.nlms(e["noisy"], e["ref"], dsp.speech_gate(e["contact"])),
    }
    enh = None
    try:
        from .enhancer import Enhancer
        enh = Enhancer(a.model, prefer_int8=not a.fp32)
        print("SANKET model:", enh.path)
        methods["sanket"] = lambda e: enh.enhance(e["noisy"], e["contact"])
        methods["sanket_nocontact"] = lambda e: enh.enhance(e["noisy"], None)
    except Exception as ex:
        print("!! SANKET model not available, evaluating baselines only:", ex)

    rows = []
    for name, fn in methods.items():
        t0 = time.time()
        for e in test:
            est = fn(e)
            r = metrics(e["clean"], est, not a.no_pesq)
            r.update(method=name, kind=e["kind"], snr_in=e["snr"])
            rows.append(r)
        print(f"  {name:17s} done in {time.time() - t0:5.1f} s")

    with open(RESULTS / "results.csv", "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["method", "kind", "snr_in"] + METRICS)
        w.writeheader()
        for r in rows:
            w.writerow({k: r[k] for k in w.fieldnames})

    names = list(methods)
    md = "# SANKET evaluation\n\n"
    md += "### Mean over all conditions\n\n| method | " + " | ".join(METRICS) + " |\n|---|---|---|---|---|\n"
    for m in names:
        md += f"| {m} | " + " | ".join(f"{mean([r[mt] for r in rows if r['method'] == m]):.3f}" for mt in METRICS) + " |\n"
    md += "\n" + table(rows, "snr_in", names, TEST_SNRS, "By input SNR (dB)")
    md += "\n" + table(rows, "kind", names, NOISE_TYPES, "By noise type")

    if enh is not None and enh.times:
        t = np.array(enh.times) * 1000
        md += (f"\n### Latency (ONNX Runtime, 1 thread)\n\nper-frame compute: median {np.median(t):.3f} ms, "
               f"p99 {np.percentile(t, 99):.3f} ms, frame period 16 ms -> real-time factor "
               f"{np.median(t) / 16:.3f}. Algorithmic delay = one 16 ms hop.\n")
        s = [r for r in rows if r["method"] == "sanket"]
        md += "\n### Design targets (SANKET, mean)\n\n"
        for snr in TEST_SNRS:
            sub = [r for r in s if r["snr_in"] == snr]
            md += (f"- input {snr:+d} dB: output SNR {mean([r['snr'] for r in sub]):.1f} dB "
                   f"(target > 15), STOI {mean([r['stoi'] for r in sub]):.3f} (target > 0.85), "
                   f"PESQ {mean([r['pesq'] for r in sub]):.2f} (target > 2.5)\n")
    (RESULTS / "summary.md").write_text(md, encoding="utf-8")
    print("\n" + md)

    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
        fig, ax = plt.subplots(1, 3, figsize=(15, 4))
        for axi, mt in zip(ax, ["si_snr", "stoi", "pesq"]):
            for m in names:
                axi.plot(TEST_SNRS, [mean([r[mt] for r in rows if r["method"] == m and r["snr_in"] == s]) for s in TEST_SNRS],
                         marker="o", label=m)
            axi.set_xlabel("input SNR (dB)")
            axi.set_title(mt)
            axi.grid(alpha=.3)
        ax[0].legend()
        plt.tight_layout()
        plt.savefig(RESULTS / "metrics.png", dpi=130)
        print("saved results/metrics.png")
    except Exception as ex:
        print("plot skipped:", ex)


if __name__ == "__main__":
    main()
