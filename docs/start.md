# Try BALM offline

[Home](../README.md) / [Guides](README.md) / First run

**[Download BALM.html](https://github.com/eclexdex/balm/raw/refs/heads/main/examples/BALM.html)**, save it and open it in a current browser. If the link shows a file preview, choose **Download raw file** on the [file page](../examples/BALM.html). Already have the repository? Open `examples/BALM.html` directly. You do not need Node.js to use it.

**Labs** uses fictional observations. **Imaging** uses an independent [public research MRI](../examples/mri/README.md). **Portal tour** shows the actual interface in isolated demo sessions. None of them connect to a patient database or accept your files.

## Compare the reports

1. **Choose Hemoglobin A1c.** The change from 5.8% to 6.1% is **0.3 percentage points**. The [Labs screen](screenshots/labs.png) shows the relative change instead: **5.2%**. Both describe the same readings.
2. **Mark June as unconfirmed.** The difference disappears. The September export can still match because that check covers only the selected September observation.
3. **Change exported value.** Expand **Inspect the FHIR data**. The file now says 6.2 while the record still says 6.1. Restore the export, then restore the reading. Those are separate actions.

Use **Reset case** to return to glucose. The [comparison rules](../portal/static/lanes/labs/lens-model.js) check a single observation at a time. A match is not a validation of the whole file.

## Explore the image

Choose **Imaging** to open a real T1-weighted research scan. The MRI and the lab example do not describe the same person.

1. **Step through the series.** Use the slice arrows or slider. Each step changes the anatomical plane on both sides.
2. **Compare the display settings.** Choose **More contrast** and drag the divider. Using the keyboard, focus the divider and press the arrow keys. The reference on the left stays fixed for the selected slice.
3. **Watch a single pixel.** On slice 3, column 131 and row 104 have a stored value of 285. Adjust width, center or inversion: the displayed shade changes but the stored value does not. Changing slices selects a different pixel at the same position.
4. **Return to the portal view.** Choose **See this MRI in the portal** to open a screenshot of the full viewer. **Back to imaging** returns to your settings.

The [source notes](../examples/mri/README.md) describe the CC0 volume, selected slices and processing. The demo uses grayscale frames derived from NIfTI. It does not upload a DICOM study.

## Browse the portal

Use the screen selector, arrow buttons or zoom control to explore all ten captures. Escape closes an enlarged view. [Read the illustrated guide without JavaScript](screenshots/README.md).

## Build from source

Use Node.js 24 from the repository root:

```sh
node examples/tour.mjs
```

Open `balm-tour.html` in your browser. The [builder](../examples/README.md) includes everything in that single file. It will not overwrite a different file.

## Test the portal

From the repository root, run the same comparison tests without opening a browser:

```sh
cd portal
node --test tests/js/labs/lens.test.mjs
```

Expect zero failures. For additional coverage, stay in `portal/`:

```sh
node --test tests/js/imaging/lut.test.mjs tests/js/imaging/viewer-core.test.mjs tests/js/account/native_consent.test.mjs tests/js/interview/conversations.test.mjs
```

These are focused JavaScript tests. They do not start the portal backend or test a clinical workflow. [See the source map](architecture.md) for the other components.

## If something goes wrong

- **Cannot find module:** start at the top of the extracted repository. Run `node --version` and check that `portal/static/lanes/labs/vendor/` is present.
- **File already exists:** the builder will not overwrite a different file. Run `node examples/tour.mjs new-tour.html` and open that copy.
- **The page shows code or stays on “Loading”:** open the generated file, not `tour.template.html`, in a browser that allows local JavaScript modules. If policy blocks local scripts, use the [Markdown tour](screenshots/README.md) instead.

[Where the values come from](../portal/deploy/ai_selfcheck.py) · [Comparison logic](../portal/static/lanes/labs/lens-model.js) · [Tests](../portal/tests/js/labs/lens.test.mjs) · [Bundled libraries](../portal/static/lanes/labs/vendor/THIRD-PARTY.txt)