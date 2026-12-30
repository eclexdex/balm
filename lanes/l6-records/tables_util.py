# Shared helper: read docling-exported JSON, return list of tables as row-major cell grids.
import os, re, unicodedata
from docling_core.types.doc import DoclingDocument

def norm(s):
    s = unicodedata.normalize("NFKD", str(s))
    s = re.sub(r"[\u2010-\u2015\u2212]", "-", s)
    s = re.sub(r"\s+", " ", s).strip().lower()
    return s

def norm_key(s):
    return re.sub(r"[^a-z0-9]+", "", norm(s))

def load_doc(path):
    import json
    with open(path) as f:
        return DoclingDocument.model_validate(json.load(f))

def table_grids(doc):
    tables = doc.tables
    tables = tables() if callable(tables) else tables
    grids = []
    for t in tables:
        try:
            df = t.export_to_dataframe()
            grids.append([list(df.columns)] + [list(r) for r in df.itertuples(index=False, name=None)])
        except Exception:
            continue
    return grids
