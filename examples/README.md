# The offline examples

[Home](../README.md) / [First run](../docs/start.md) / Example source

**[Download the standalone file](https://github.com/eclexdex/balm/raw/refs/heads/main/examples/BALM.html)** or open `examples/BALM.html` in a local checkout. The file works without a network connection. No setup command is required to view it.

## What runs

| Tab | Code that runs in the browser | Data source |
| --- | --- | --- |
| Labs | [Lens](../portal/static/lanes/labs/lens-model.js) compares observations and checks one against an export. | Dates and results from the self-check; a sample FHIR bundle built in memory. |
| Imaging | The [portal’s display code](../portal/static/lanes/imaging/lut.js) maps stored pixels to shades of gray. | [15 public MRI planes](mri/README.md) decoded as 16-bit grayscale. No upload or DICOM parsing. |
| Portal tour | A screen selector and zoom controls. | [Ten captures](../docs/screenshots/README.md) from isolated demo sessions, including two local views of the public MRI. |

## Reproduce it

From the repository root with Node.js 24:

```sh
node examples/tour.mjs
node examples/check.mjs
```

The [builder](tour.mjs) fills the [HTML template](tour.template.html) with the modules, artwork, screenshots and [library notices](../portal/static/lanes/labs/vendor/THIRD-PARTY.txt). It rewrites the Lens dependency path to an embedded module URL. There is no package installation or remote CDN.

The [checks](check.mjs) rebuild the file in a temporary directory and compare it byte for byte with the committed copy. They also check the embedded screenshots, local guide links and the pixel fixture against a reference digest, then run focused portal tests. This is not a production deployment test.

The reference digest covers all 15 [MRI planes](mri/README.md) together, in ascending order as little-endian unsigned 16-bit samples. The [series loader](study.mjs) uses the portal PNG decoder. The research scan and the invented lab values are unrelated.

[Updating the download](../CONTRIBUTING.md#updating-the-offline-example) · [How the services fit together](../docs/architecture.md)