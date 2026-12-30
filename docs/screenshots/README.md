# Ten screens inside BALM

[Home](../../README.md) / [Guides](../README.md) / Portal tour

Eight screens show a fictional account on an isolated copy of the deployed build. The two imaging screens show a **separate public brain MRI** in this repository’s portal code, with a local test account and study list. Select an image for full resolution.

[Reports](#reports) · [Timeline](#timeline) · [Imaging](#imaging) · [Permissions](#permissions) · [First visit](#first-visit)

## Reports

The latest panel flags glucose and A1c. Look at the **Change** column, then the collection date. A value outside a listed range and a change over time answer different questions.

[![Labs: glucose and hemoglobin A1c on a synthetic metabolic panel](labs.png)](labs.png)

[Try comparing the two reports offline →](../start.md)

## Timeline

Use the date filters to put the fictional lab reports and visit in order. Opening the underlying record tells you whether someone entered it by hand or it came from a file.

[![Timeline with six entries and filters for record type and date](timeline.png)](timeline.png)

<details>
<summary>Check the source of the condition in Records</summary>

The condition in this example was entered by hand. A separate report has not been attached to that entry.

[![Records list showing the source of a manually added condition](records.png)](records.png)

</details>

## Imaging

[Try the interactive image comparison](../start.md#explore-the-image) before looking at the full viewer below.

This is image 3 of 15 in BALM’s Imaging Review screen. The unmodified viewer rendered a real T1-weighted MRI from [OpenNeuro ds000114](../../examples/mri/README.md). A local test harness supplied the public frames and study metadata, not a production account or a DICOM upload.

[![Public brain MRI in BALM Imaging Review with slice, playback, contrast and zoom controls](imaging-viewer.png)](imaging-viewer.png)

<details>
<summary>See the study list and export warning</summary>

Removing identifying metadata does not remove text embedded in the image pixels.

[![Imaging study list with date, image count and download warning](imaging-list.png)](imaging-list.png)

</details>

## Permissions

Storing a record and asking AI to help read it are distinct choices. In **Account → Consents**, review the switch for each use. **Access history** is a separate tab.

[![Account consents showing separate permissions for storage and AI assistance](consents.png)](consents.png)

<details>
<summary>See the account controls</summary>

[![Profile, security, consents, data and access history tabs](account.png)](account.png)

</details>

## First visit

<details>
<summary>Sign-in, guided onboarding and the Today workspace</summary>

[![BALM sign-in form with blank fields](login.png)](login.png)

[![Welcome screen with the Tree of Life and guided setup](onboarding.png)](onboarding.png)

[![Today workspace and tools, including a DNA/RNA card marked Coming soon](home.png)](home.png)

The DNA/RNA card shown here is a placeholder. The [research code](../architecture.md#research-tools) is separate from that interface.

</details>

[Run Lens offline](../start.md) · [Explore the portal source](../../portal/README.md) · [Back to BALM](../../README.md)