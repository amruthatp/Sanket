"""Download real speech + noise datasets into raw_data/ (resumable, skips what is already there).

    python get_datasets.py --list                       # show what can be downloaded and how big
    python get_datasets.py --sets librispeech-small,esc50,demand
    python get_datasets.py --sets all                   # also LibriSpeech train-clean-100 (6.3 GB)
    python get_datasets.py --kaggle chrisfilo/urbansound8k   # any Kaggle dataset (needs kaggle.json, see FINAL_GUIDE.md)

Then:  python prepare_data.py
Every download is optional. If one fails (network / site moved) the script prints why and continues with the rest.
"""
import argparse
import shutil
import sys
import tarfile
import time
import urllib.request
import zipfile
from pathlib import Path

RAW = Path(__file__).resolve().parent / "raw_data"

DEMAND = ["DKITCHEN", "DLIVING", "DWASHING", "NFIELD", "NPARK", "NRIVER", "OHALLWAY", "OMEETING", "OOFFICE",
          "PCAFETER", "PRESTO", "PSTATION", "SPSQUARE", "STRAFFIC", "TBUS", "TCAR", "TMETRO"]

SETS = {
    "librispeech-small": dict(kind="speech", size="0.34 GB", urls=["https://www.openslr.org/resources/12/dev-clean.tar.gz",
                                                                    "https://www.openslr.org/resources/12/test-clean.tar.gz"]),
    "librispeech-100": dict(kind="speech", size="6.3 GB", urls=["https://www.openslr.org/resources/12/train-clean-100.tar.gz"]),
    "esc50": dict(kind="noise", size="0.6 GB", urls=["https://github.com/karolpiczak/ESC-50/archive/refs/heads/master.zip"]),
    "demand": dict(kind="noise", size="~2.5 GB (17 zips, 16 kHz)",
                   urls=[f"https://zenodo.org/records/1227121/files/{n}_16k.zip" for n in DEMAND]),
}
DEFAULT = ["librispeech-small", "esc50", "demand"]


def download(url, dest):
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.exists() and dest.stat().st_size > 0:
        print("  already downloaded:", dest.name)
        return True
    tmp = dest.with_suffix(dest.suffix + ".part")
    print("  downloading", url)
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 sanket-dataset-downloader"})
        with urllib.request.urlopen(req, timeout=60) as r, open(tmp, "wb") as f:
            total = int(r.headers.get("Content-Length") or 0)
            got, t0 = 0, time.time()
            while True:
                b = r.read(1 << 20)
                if not b:
                    break
                f.write(b)
                got += len(b)
                if time.time() - t0 > 2:
                    t0 = time.time()
                    pct = f" {100 * got / total:.0f}%" if total else ""
                    print(f"    {got / 1e6:.0f} MB{pct}", end="\r", flush=True)
        tmp.rename(dest)
        print(f"    done ({dest.stat().st_size / 1e6:.0f} MB)          ")
        return True
    except Exception as e:
        print(f"  FAILED: {e}")
        if tmp.exists():
            tmp.unlink()
        return False


def extract(archive, out):
    out.mkdir(parents=True, exist_ok=True)
    print("  extracting", archive.name)
    try:
        if archive.suffix == ".zip":
            with zipfile.ZipFile(archive) as z:
                z.extractall(out)
        else:
            with tarfile.open(archive) as t:
                t.extractall(out)
        return True
    except Exception as e:
        print("  extract FAILED:", e, "- delete the file and run again")
        return False


def get_set(name):
    info = SETS[name]
    print(f"\n== {name}  ({info['kind']}, {info['size']})")
    folder = RAW / info["kind"] / name
    for url in info["urls"]:
        arch = RAW / "_downloads" / url.split("/")[-1].replace("master.zip", name + ".zip")
        if download(url, arch):
            marker = folder / f".done_{arch.name}"
            if not marker.exists():
                if extract(arch, folder):
                    marker.touch()


def get_kaggle(slug):
    print(f"\n== kaggle: {slug}")
    if shutil.which("kaggle") is None:
        print("  the 'kaggle' command is missing: pip install kaggle   (then put kaggle.json in ~/.kaggle, see FINAL_GUIDE.md)")
        return
    import subprocess
    out = RAW / "noise" / ("kaggle_" + slug.replace("/", "_"))
    out.mkdir(parents=True, exist_ok=True)
    r = subprocess.run(["kaggle", "datasets", "download", "-d", slug, "-p", str(out), "--unzip"])
    if r.returncode != 0:
        print("  kaggle download FAILED (wrong slug, no accepted terms, or no API token). Everything else still works.")
    else:
        print("  ok ->", out, "  (prepare_data.py treats it as NOISE; use --kaggle-speech to treat it as speech)")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--list", action="store_true")
    ap.add_argument("--sets", default=",".join(DEFAULT), help="comma list or 'all'. Options: " + ", ".join(SETS))
    ap.add_argument("--kaggle", action="append", default=[], help="Kaggle dataset slug (owner/name); repeatable")
    a = ap.parse_args()
    if a.list:
        for k, v in SETS.items():
            print(f"{k:18s} {v['kind']:7s} {v['size']:28s} {v['urls'][0]}")
        print("\nKaggle (optional, needs account + API token): chrisfilo/urbansound8k (noise), any other slug via --kaggle")
        return
    names = list(SETS) if a.sets == "all" else [s.strip() for s in a.sets.split(",") if s.strip()]
    for n in names:
        if n not in SETS:
            print("unknown set:", n, "- options:", ", ".join(SETS))
            sys.exit(1)
        get_set(n)
    for slug in a.kaggle:
        get_kaggle(slug)
    print("\nDownloads finished. Next:  python prepare_data.py")


if __name__ == "__main__":
    main()
