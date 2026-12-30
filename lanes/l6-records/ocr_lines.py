# S2-L6b: raw RapidOCR pass over each degraded scan PNG to harvest per-text-line confidence.
# (Docling's ProvenanceItem carries no score; we join these line scores onto Docling cells later.)
import os, sys, json
HERE = os.path.dirname(os.path.abspath(__file__))
import numpy as np
from rapidocr import RapidOCR

out = {}
engines = {}
for png in sorted(__import__("glob").glob(os.path.join(HERE, "scans", "scan*.png"))):
    base = os.path.splitext(os.path.basename(png))[0]
    if base not in engines:
        engines[base] = None  # single shared engine below
eng = RapidOCR()
for png in sorted(__import__("glob").glob(os.path.join(HERE, "scans", "scan*.png"))):
    base = os.path.splitext(os.path.basename(png))[0]
    res = eng(png)
    lines = []
    # rapidocr 3.x: res has .boxes/.txts/.scores or iteration of (box,text,score)
    if hasattr(res, "txts") and hasattr(res, "scores"):
        for b, t, s in zip(res.boxes, res.txts, res.scores):
            lines.append({"box": np.asarray(b).tolist(), "text": str(t), "score": float(s)})
    elif res is not None:
        for item in res:
            b, t, s = item
            lines.append({"box": np.asarray(b).tolist(), "text": str(t), "score": float(s)})
    out[base] = lines
    print(base, len(lines), "lines; mean score",
          round(sum(l["score"] for l in lines) / max(len(lines), 1), 3))
with open(os.path.join(HERE, "scans", "ocr_lines.json"), "w") as f:
    json.dump(out, f)
