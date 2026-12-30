# S2-L6b: render wave-1 synthetic PDFs to images and degrade them into synthetic "scans".
# Synthetic data only; all outputs inside the lane dir. CPU/PIL/cv2 only.
import os, json, io
import numpy as np
import cv2
import pypdfium2 as pdfium
from PIL import Image, ImageFilter

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "scans")
os.makedirs(OUT, exist_ok=True)
DPI = 300
SCALE = DPI / 72.0  # pdf points -> px at 300 dpi

rng = np.random.default_rng(20261028)

def render(pdf_path):
    pdf = pdfium.PdfDocument(pdf_path)
    bmp = pdf[0].render(scale=SCALE)
    return Image.fromarray(np.asarray(bmp.to_pil().convert("RGB")))

def add_noise(img, sigma):
    a = np.asarray(img).astype(np.int16)
    a += rng.normal(0, sigma, a.shape).astype(np.int16)
    return Image.fromarray(np.clip(a, 0, 255).astype(np.uint8))

def jpeg_degrade(img, quality):
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=quality)
    buf.seek(0)
    return Image.open(buf).convert("RGB")

def rotate(img, deg):
    return img.rotate(deg, expand=True, fillcolor=(255, 255, 255), resample=Image.BICUBIC)

def blur(img, r):
    return img.filter(ImageFilter.GaussianBlur(r))

def perspective_skew(img, jitter):
    """Phone-photo-like homography: source full frame -> jittered quad."""
    a = np.asarray(img)
    h, w = a.shape[:2]
    src = np.float32([[0, 0], [w, 0], [w, h], [0, h]])
    dx = np.array([j[0] for j in jitter], dtype=np.float32)
    dy = np.array([j[1] for j in jitter], dtype=np.float32)
    # fit output image with margins so nothing is cut
    mx = max(abs(j[0]) for j in jitter) + 4
    my = max(abs(j[1]) for j in jitter) + 4
    W2, H2 = w + 2 * mx, h + 2 * my
    dst = np.float32([[mx + dx[0], my + dy[0]], [mx + w + dx[1], my + dy[1]],
                      [mx + w + dx[2], my + h + dy[2]], [mx + dx[3], my + h + dy[3]]])
    M = cv2.getPerspectiveTransform(src, dst)
    out = cv2.warpPerspective(a, M, (int(W2), int(H2)), borderMode=cv2.BORDER_CONSTANT,
                              borderValue=(255, 255, 255))
    return Image.fromarray(out)

JOBS = [
    {"out": "scan1_doc1_cbc", "src": "doc1_lab_cbc_cea.pdf",
     "rotate": 2.5, "blur": 1.3, "jpeg": 55, "noise": 10.0},
    {"out": "scan2_doc4_cmp", "src": "doc4_lab_cmp.pdf",
     "skew": [(18, 42), (-26, 8), (30, -14), (-18, 22)],  # phone-photo perspective
     "rotate": -1.2, "blur": 1.0, "jpeg": 60, "noise": 8.0},
    {"out": "scan3_doc2_path", "src": "doc2_pathology.pdf",
     "rotate": -2.2, "blur": 1.6, "jpeg": 50, "noise": 12.0},
]

meta = {}
for j in JOBS:
    img = render(os.path.join(HERE, j["src"]))
    steps = {"source_pdf": j["src"], "render_dpi": DPI}
    if "skew" in j:
        img = perspective_skew(img, j["skew"]); steps["skew_quad_px"] = j["skew"]
    if "rotate" in j:
        img = rotate(img, j["rotate"]); steps["rotate_deg"] = j["rotate"]
    if j.get("blur"):
        img = blur(img, j["blur"]); steps["gaussian_blur_radius"] = j["blur"]
    img = jpeg_degrade(img, j["jpeg"]); steps["jpeg_quality"] = j["jpeg"]
    if j.get("noise"):
        img = add_noise(img, j["noise"]); steps["gaussian_noise_sigma"] = j["noise"]
    png = os.path.join(OUT, j["out"] + ".png")
    pdfp = os.path.join(OUT, j["out"] + ".pdf")
    img.save(png)
    # PIL PDF save re-encodes with DCT (adds one more JPEG pass -- realistic scanner/phone pipeline)
    img.save(pdfp, "PDF", resolution=DPI)
    steps["final_size_px"] = list(img.size)
    meta[j["out"]] = steps
    print(j["out"], img.size, "-> done")

with open(os.path.join(OUT, "scans_meta.json"), "w") as f:
    json.dump({"synthetic": True, "dpi": DPI, "scans": meta}, f, indent=1)
print("wrote", os.path.join(OUT, "scans_meta.json"))
