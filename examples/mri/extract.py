"""Recreate BALM's public MRI demonstration planes from one pinned CC0 source.

No remote requests. Refuses any other input before loading a volume.
See README.md for source, algorithms and reproduction instructions.
"""
from hashlib import sha256
from pathlib import Path
import argparse

import nibabel as nib
import numpy as np
from PIL import Image

DIGEST = "2bbe4430223d9b9ce47d4dab3ff398a69fefbb481cbf3bd136e07f363a73919c"


def extract(source: Path, destination: Path) -> None:
    if source.stat().st_size != 8677710 or sha256(source.read_bytes()).hexdigest() != DIGEST:
        raise SystemExit("Expected the pinned OpenNeuro ds000114 v1.0.2 T1w file only.")
    img = nib.as_closest_canonical(nib.load(source))
    if img.shape != (256, 156, 256) or nib.aff2axcodes(img.affine) != ("R", "A", "S"):
        raise SystemExit("Unexpected volume geometry.")
    # One millimetre per display pixel. Flip rows to put anterior at the top.
    # Preserve scanner tilt: these are native near-axial planes, not registration.
    dy = float(img.header.get_zooms()[1])
    rows = (101.5 - np.arange(204)) / dy + 77.5
    source_rows = np.arange(156)
    data = img.get_fdata()
    destination.mkdir(parents=True, exist_ok=True)
    for z in range(144, 187, 3):
        plane = np.stack([
            np.interp(rows, source_rows, col, left=0, right=0)
            for col in data[24:228, :, z]
        ], axis=1)
        # Plain grayscale samples, without any source file headers or tags.
        pixels = np.rint(plane).clip(0, 65535).astype(np.uint16)
        Image.fromarray(pixels).save(destination / f"axial-{z}.png", compress_level=9)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("destination", type=Path)
    args = parser.parse_args()
    extract(args.source, args.destination)
