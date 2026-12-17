"""Export best checkpoint -> ONNX (fp32) -> INT8 dynamic quantisation, then verify both.

  python -m sanket.export_onnx
"""
import argparse
import numpy as np
import torch

from .dsp import NBINS, si_snr_db
from .model import SanketNet
from .paths import CKPT, MODELS


def export(model, path):
    x = torch.zeros(1, 1, 4, NBINS)
    h = torch.zeros(model.layers, 1, model.hidden)
    kw = dict(input_names=["spec", "h_in"], output_names=["mask", "h_out"], opset_version=17,
              do_constant_folding=True)
    try:
        torch.onnx.export(model, (x, h), str(path), dynamo=False, **kw)
    except TypeError:                      # older torch: no `dynamo` argument
        torch.onnx.export(model, (x, h), str(path), **kw)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--ckpt", default=str(CKPT / "best.pt"))
    a = ap.parse_args()

    ck = torch.load(a.ckpt, map_location="cpu")
    c = ck["cfg"]
    model = SanketNet(c["hidden"], c["ch"], c["layers"])
    model.load_state_dict(ck["model"])
    model.eval()
    print(f"loaded {a.ckpt} (step {ck['step']}, val SI-SNR {ck['val']:.2f} dB)")

    fp32 = MODELS / "sanket_fp32.onnx"
    int8 = MODELS / "sanket_int8.onnx"
    export(model, fp32)
    print("exported", fp32)

    import onnxruntime as ort
    from .enhancer import Enhancer

    # 1) fp32 ONNX must match torch over a 30-frame sequence with carried state
    rng = np.random.default_rng(0)
    seq = (rng.standard_normal((1, 30, 4, NBINS)) * 3).astype(np.float32)
    with torch.no_grad():
        ref, _ = model(torch.from_numpy(seq))
    sess = ort.InferenceSession(str(fp32), providers=["CPUExecutionProvider"])
    h = np.zeros((model.layers, 1, model.hidden), np.float32)
    got = []
    for t in range(30):
        m, h = sess.run(["mask", "h_out"], {"spec": seq[:, t:t + 1], "h_in": h})
        got.append(m)
    err = np.abs(np.concatenate(got, 1) - ref.numpy()).max()
    print(f"torch vs ONNX fp32 max |diff| = {err:.2e}")
    assert err < 1e-3, "ONNX export does not match PyTorch"

    # 2) INT8 dynamic quantisation of the Linear/MatMul layers
    try:
        from onnxruntime.quantization import quantize_dynamic, QuantType
        quantize_dynamic(str(fp32), str(int8), weight_type=QuantType.QInt8,
                         op_types_to_quantize=["MatMul", "Gemm"])
        print("quantised ->", int8)
    except Exception as e:
        print("INT8 quantisation failed, fp32 model will be used:", e)
        return

    # 3) keep INT8 only if it does not hurt quality (< 0.5 dB SI-SNR loss on 12 val clips)
    from .data import SpeechBank, NoiseBank, make_example
    vr = np.random.default_rng(321)
    sp, nb = SpeechBank("val"), NoiseBank("val")
    ex = [make_example(vr, 32000, sp, nb) for _ in range(12)]
    res = {}
    for name, p in (("fp32", fp32), ("int8", int8)):
        en = Enhancer(p)
        res[name] = np.mean([si_snr_db(e["clean"], en.enhance(e["noisy"], e["contact"])) for e in ex])
        print(f"  {name}: mean SI-SNR {res[name]:.2f} dB, median frame time {np.median(en.times) * 1000:.3f} ms")
    if res["int8"] < res["fp32"] - 0.5:
        print("INT8 loses more than 0.5 dB -> removing it, fp32 will be used")
        int8.unlink()
    else:
        print("INT8 accepted.")
    print("next: python -m sanket.evaluate")


if __name__ == "__main__":
    main()
