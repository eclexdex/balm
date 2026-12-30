# MRI sample · OpenNeuro ds000114

[Home](../../README.md) / [Offline examples](../README.md) / Image source

[![BALM grayscale renders of three axial MRI planes](../../docs/art/mri.png)](../../docs/screenshots/imaging-viewer.png)

## Source and rights

The images are derived from a real anatomical T1-weighted MRI, not an illustration, an AI reconstruction or a scan from a BALM account. The data are independent of the fictional lab example.

**Credit:** Gorgolewski KJ, Storkey A, Bastin ME, Whittle IR, Wardlaw JM and Pernet CR. [A test-retest fMRI dataset for motor, language and spatial attention functions](https://pmc.ncbi.nlm.nih.gov/articles/PMC3641991/). The study includes structural T1-weighted data alongside its functional imaging.

- Dataset: [OpenNeuro ds000114, version 1.0.2](https://doi.org/10.18112/openneuro.ds000114.v1.0.2).
- License: **CC0**, as recorded in the [versioned dataset description](https://raw.githubusercontent.com/OpenNeuroDatasets/ds000114/1.0.2/dataset_description.json). This is separate from the code license.
- Input: [test-session T1w file, pinned archive pointer](https://github.com/OpenNeuroDatasets/ds000114/blob/1.0.2/sub-01/ses-test/anat/sub-01_ses-test_T1w.nii.gz). The compressed NIfTI file is 8,677,710 bytes; its SHA-256 is `2bbe4430223d9b9ce47d4dab3ff398a69fefbb481cbf3bd136e07f363a73919c`.

## What BALM displays

The [extractor](extract.py) reorders the volume to its nearest RAS orientation. It selects zero-based planes 144 through 186 at intervals of three. These are near-axial sections in the native acquisition, not a registered atlas. The displayed index starts at 1, so **slice 3 is plane 150**.

The extractor keeps columns 24–227, flips the row direction for display and linearly resamples the rows to square 1 mm spacing. The result is fifteen 204 × 204 grayscale PNGs with 16-bit samples. They carry no original NIfTI headers. No other planes or complete source volume are distributed here.

The [portal decoder and display routines](../../portal/static/lanes/imaging/lut.js) map samples to display shades. The reference uses a window width of 970 and a center of 555, chosen for the demo. The README strip shows planes 144, 156 and 174 with that same window, enlarged for presentation. The animation is a recording of selected steps in the offline viewer. The [portal capture](../../docs/screenshots/imaging-viewer.png) uses locally supplied study and frame responses with the unmodified BALM interface.

## Reproduce the slices

You only need Python to reproduce the image assets, not to view them. Download the [public input](https://s3.amazonaws.com/openneuro.org/ds000114/sub-01/ses-test/anat/sub-01_ses-test_T1w.nii.gz) **outside the checkout** as `public-T1.nii.gz`. From the repository root, in a separate Python 3.12 virtual environment:

```sh
python -m pip install nibabel==5.5.0 numpy==2.6.0 Pillow==13.0.0
python examples/mri/extract.py ../public-T1.nii.gz ../balm-slices
```

The extractor rejects any input with a different size or digest. Compare decoded pixels rather than compressed PNG bytes, which can vary between encoders. `node examples/check.mjs` checks that the pixels embedded in the offline example match the repository PNGs and the reference digest. These images are for software demonstration, not clinical interpretation.
