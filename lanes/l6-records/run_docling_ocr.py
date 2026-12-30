# S2-L6b: Docling CPU OCR path (RapidOCR/onnxruntime, no GPU, no vision models).
import os, sys, time, json, glob
HERE = os.path.dirname(os.path.abspath(__file__))
os.environ.setdefault("HF_HOME", os.path.join(HERE, "artifacts", "hf"))
os.environ.setdefault("XDG_CACHE_HOME", os.path.join(HERE, "artifacts", "xdg"))
from docling.document_converter import DocumentConverter, PdfFormatOption
from docling.datamodel.base_models import InputFormat
from docling.datamodel.pipeline_options import PdfPipelineOptions, RapidOcrOptions
import docling
print("docling:", getattr(docling, "__version__", "?"))

opts = PdfPipelineOptions()
opts.do_ocr = True
opts.ocr_options = RapidOcrOptions()
opts.do_table_structure = True
conv = DocumentConverter(format_options={InputFormat.PDF: PdfFormatOption(pipeline_options=opts)})

timings = {}
scans = sorted(glob.glob(os.path.join(HERE, "scans", "scan*.pdf")))
# warm-up convert (first call pays model load); measure on the real docs after warmup
t0 = time.perf_counter()
conv.convert(scans[0]); warm = time.perf_counter() - t0
print(f"warm-up (incl. one-time model load): {warm:.1f}s on {os.path.basename(scans[0])}")
for i, pdf in enumerate(scans):
    base = os.path.splitext(os.path.basename(pdf))[0]
    if i == 0:
        # re-time first doc is unreliable (models already loaded -> convert again for warm time)
        t0 = time.perf_counter(); res = conv.convert(pdf); dt = time.perf_counter() - t0
    else:
        t0 = time.perf_counter(); res = conv.convert(pdf); dt = time.perf_counter() - t0
    doc = res.document
    with open(os.path.join(HERE, "scans", base + ".docling.json"), "w") as f:
        f.write(doc.model_dump_json())
    with open(os.path.join(HERE, "scans", base + ".md"), "w") as f:
        f.write(doc.export_to_markdown())
    npages = max(len(doc.pages), 1)
    timings[base] = {"seconds": round(dt, 2), "pages": npages, "sec_per_page": round(dt / npages, 2)}
    print(f"{base}: {dt:.2f}s")
timings["_warmup_first_convert_including_model_load"] = round(warm, 2)
with open(os.path.join(HERE, "scans", "ocr_timings.json"), "w") as f:
    json.dump(timings, f, indent=1)
