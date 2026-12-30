# Runs Docling (CPU, no OCR) on each synthetic PDF; saves md + json + timings.
import os, sys, time, json, glob
HERE = os.path.dirname(os.path.abspath(__file__))
os.environ.setdefault("HF_HOME", os.path.join(HERE, "artifacts", "hf"))
os.environ.setdefault("XDG_CACHE_HOME", os.path.join(HERE, "artifacts", "xdg"))
from docling.document_converter import DocumentConverter, PdfFormatOption
from docling.datamodel.base_models import InputFormat
from docling.datamodel.pipeline_options import PdfPipelineOptions
import docling
print("docling version:", getattr(docling, "__version__", "?"))

opts = PdfPipelineOptions()
opts.do_ocr = False          # born-digital PDFs; keeps it CPU-only, no OCR engines
opts.do_table_structure = True
conv = DocumentConverter(format_options={InputFormat.PDF: PdfFormatOption(pipeline_options=opts)})

timings = {}
for pdf in sorted(glob.glob(os.path.join(HERE, "doc*.pdf"))):
    base = os.path.splitext(os.path.basename(pdf))[0]
    t0 = time.perf_counter()
    res = conv.convert(pdf)
    dt = time.perf_counter() - t0
    doc = res.document
    with open(os.path.join(HERE, base + ".md"), "w") as f:
        f.write(doc.export_to_markdown())
    with open(os.path.join(HERE, base + ".docling.json"), "w") as f:
        f.write(doc.model_dump_json())
    npages = len(doc.pages)
    timings[base] = {"seconds": round(dt, 2), "pages": npages,
                     "sec_per_page": round(dt / max(npages, 1), 2)}
    print(f"{base}: {dt:.2f}s for {npages} page(s)")
with open(os.path.join(HERE, "timings.json"), "w") as f:
    json.dump(timings, f, indent=1)
tot_s = sum(v["seconds"] for v in timings.values())
tot_p = sum(v["pages"] for v in timings.values())
print(f"TOTAL: {tot_s:.2f}s / {tot_p} pages = {tot_s/tot_p:.2f}s per page (includes first-run model load)")
