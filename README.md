> *I dedicate BALM to my best friend, who’s battling stage 3 cancer. I hope this tool helps others ask better questions, make sense of their records, and feel a little less alone.*

[![BALM — Your records. Your keys. Your proof.](docs/art/balm.jpg)](docs/screenshots/README.md)

<p align="center">
  <a href="https://github.com/eclexdex/balm/raw/refs/heads/main/examples/BALM.html"><strong>Download the offline demo ↓</strong></a> ·
  <a href="docs/screenshots/README.md">Portal tour</a> ·
  <a href="docs/self-hosting.md">Self-hosting</a> ·
  <a href="docs/architecture.md">Architecture</a> ·
  <a href="docs/README.md">All guides</a>
</p>

**BALM is a self-hosted personal health record.** Put lab reports, scans, medicines and visits on one timeline. Follow a result back to its source, choose when AI can help and see who accessed your records.

## Inside the portal

**Today** is your BALM dashboard. From here you can add a report, compare lab results or prepare questions for your next visit.

[![BALM’s Today dashboard with the All tools sidebar, Add records and Ask my records buttons, and shortcuts for reviewing evidence and preparing for a visit.](docs/screenshots/home.png)](docs/screenshots/home.png)

*BALM portal shown with a fictional account.* [Enlarge the dashboard](docs/screenshots/home.png)

[Trace a visit on the timeline](docs/screenshots/README.md#timeline) · [Review permissions](docs/screenshots/README.md#permissions) · [Follow a case to a human decision](docs/case-review.md)

## One MRI, fifteen slices

On the dashboard, choose **Records → Imaging Review** to open a scan. To explore a sample MRI without an account or server, [download BALM.html](https://github.com/eclexdex/balm/raw/refs/heads/main/examples/BALM.html) and open it in your browser.

[![Three axial views from the same T1-weighted brain MRI, rendered by BALM: planes 144, 156 and 174. Open the full portal viewer.](docs/art/mri.png)](docs/screenshots/imaging-viewer.png)

The strip shows planes **144, 156 and 174**. Open **Imaging** to step through all 15 slices. Choose **More contrast** and drag the divider. The pixels are the same on both sides; only the display settings change. [Enlarge the strip](docs/art/mri.png) · [See the viewer controls](docs/screenshots/imaging-viewer.png)

[![BALM’s offline viewer stepping through a public MRI series, with a movable divider and grayscale controls.](docs/art/imaging.gif)](docs/start.md#explore-the-image)

These images come from the T1-weighted anatomical scan in **OpenNeuro ds000114** (Gorgolewski et al., CC0). BALM’s [imaging code](portal/static/lanes/imaging/lut.js) renders the slices. [Source and processing](examples/mri/README.md) · [Full portal view](docs/screenshots/README.md#imaging)

## Advocate for yourself

**You got the MRI report, but not the images.** Your next specialist needs the scan. In **Care → Advocacy**, you can ask the imaging center for the full image series in DICOM format and keep a record of the reply.

BALM helps you exercise your rights as a patient by drafting formal letters and documents that cite U.S. federal rules. You choose the records, the recipient and how you want the copies delivered.

[![BALM’s Advocacy editor with a fictional HIPAA request for MRI images and controls to download or print the letter.](docs/art/advocacy.png)](docs/art/advocacy.png)

*Fictional example from BALM’s letter editor.* [Read the full sample letter](docs/advocacy.md#sample-records-request) · [Enlarge the editor](docs/art/advocacy.png)

- **Get your records.** Draft a HIPAA access request, track what arrives and prepare a second request if something is still missing.
- **Challenge an error.** Ask for an amendment to your chart. If the office denies it, write a statement of disagreement in your own words.
- **Escalate a concern.** Use your dated notes and correspondence to prepare a complaint to the U.S. Department of Health and Human Services’ Office for Civil Rights.

**You decide what goes out.** Review and edit the wording, then download or print the document. BALM never signs, sends or files it for you.

[Walk through a request and follow-up →](docs/advocacy.md)

## What changed since June?

In this fictional lab case, glucose rose 7.7% and A1c rose 5.2%. Open **Labs** to compare June with September, then mark June as unconfirmed. Lens pauses the comparison instead of showing a misleading number.

[![September metabolic panel. Glucose: 112 mg/dL, up 7.7%. A1c: 6.1%, up 5.2%. Open the full Labs screen.](docs/art/panel.png)](docs/screenshots/labs.png)

The export is a separate question. Choose **Change exported value**. BALM catches a mismatch in the sample FHIR file without changing the original reading. [Follow the numbers →](docs/start.md#compare-the-reports)

## What the engine was tested against

[ClinVar](https://www.ncbi.nlm.nih.gov/clinvar/) supplied reference classifications. [gnomAD](https://gnomad.broadinstitute.org/) supplied population frequencies. A separate [BRCA1 study](https://pmc.ncbi.nlm.nih.gov/articles/PMC6181777/) supplied experimental data. The MRI above demonstrates rendering, not diagnostic accuracy.

[Public data, calibration and limitations →](docs/public-data.md)

## For developers

From the repository root, use **Node.js 24** to reproduce the download and run the focused checks. These commands do not start a server.

```sh
node examples/tour.mjs
node examples/check.mjs
```

[Agent runbook](docs/RUNBOOK.md) · [Engine guide](docs/engine.md) · [Portal](portal/README.md) · [Case services](spine/README.md) · [Contribute](CONTRIBUTING.md)

---

Created by Alexander Wayne Mann with AI assistance.

[Apache 2.0](LICENSE) · [Privacy & security](SECURITY.md) · [Original source certificate](CERTIFICATE.md) · [What changed](CHANGELOG.md)

BALM is research software, not a clinically validated diagnostic device. Use synthetic data for contributions. The documented public MRI is separate from the fictional account. Third-party components, models and datasets have their own terms.
