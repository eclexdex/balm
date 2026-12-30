"""Window presets per modality (starting points; the viewer can always drag).

CT presets are Hounsfield units and only make sense when the rescale
(modality LUT) is known — the viewer gates them on that. All values are
conventional display starting points, not clinical advice.
"""
from __future__ import annotations

PRESETS: dict[str, list[dict]] = {
    "CT": [
        {"id": "ct-soft", "label": "Soft tissue 40/400", "center": 40, "width": 400},
        {"id": "ct-lung", "label": "Lung -600/1500", "center": -600, "width": 1500},
        {"id": "ct-bone", "label": "Bone 300/1500", "center": 300, "width": 1500},
    ],
    "MR": [
        {"id": "mr-t1", "label": "T1-like 400/800", "center": 400, "width": 800},
        {"id": "mr-t2", "label": "T2-like 600/1200", "center": 600, "width": 1200},
    ],
    "CR": [
        {"id": "cr-chest", "label": "Chest 350/1500", "center": 350, "width": 1500},
        {"id": "cr-bone", "label": "Bone 300/1500", "center": 300, "width": 1500},
    ],
    "DX": [
        {"id": "dx-chest", "label": "Chest 350/1500", "center": 350, "width": 1500},
    ],
    "US": [],
    "PT": [
        {"id": "pt-hot", "label": "Uptake 0/5", "center": 2.5, "width": 5},
    ],
}


def presets_for(modality: str) -> list[dict]:
    """Presets for a modality (never None; unknown modalities get [])."""
    return list(PRESETS.get(str(modality or "").upper(), []))
