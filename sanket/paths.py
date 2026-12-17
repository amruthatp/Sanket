from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"
CKPT = ROOT / "checkpoints"
MODELS = ROOT / "models"
RESULTS = ROOT / "results"
KEYS = ROOT / "keys"

for _p in (CKPT, MODELS, RESULTS, KEYS):
    _p.mkdir(exist_ok=True)
