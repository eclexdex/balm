# Contributing to BALM

[Home](README.md) / Contributing

A useful contribution starts with one thing a person should be able to do. For example: “When one report is still awaiting review, do not show a numeric change.” Pair it with a synthetic example that demonstrates the behavior.

**Never submit patient information, credentials or private infrastructure details.** For confidential concerns, use the [security policy](SECURITY.md), not an issue or pull request.

## First change

1. [Run the offline example](docs/start.md), then use the [source map](docs/architecture.md) to find the relevant component.
2. Reproduce the problem with invented values. Add a regression test that fails before the fix. Include a counterexample that should still work.
3. Keep changes focused. If you change a permission, test withdrawal and a second fictional account. If you change a comparison, test a missing or ambiguous input as well as a valid one.
4. Run the relevant tests from their component directory. For the introductory portal checks and documentation links, use the command below from the repository root.

```sh
node examples/check.mjs
```

This requires Node.js 24. It runs focused portal tests, checks the introductory documentation links and builds a temporary offline example. It does not exercise the production backend.

## Updating the offline example

Edit the source under [examples](examples/README.md), never the generated HTML. If an embedded module, screenshot or notice changes, build a fresh copy from the repository root. On macOS or Linux:

```sh
node examples/tour.mjs
```

Open the resulting `balm-tour.html` offline. Check both lab tests, the rejected comparison, the mismatched export, the imaging divider and the gallery on wide and narrow screens. If the builder refuses to replace an older local file, move that file aside first. Only after reviewing the new copy:

```sh
cp balm-tour.html examples/BALM.html
node examples/check.mjs
```

The [MRI sample](examples/mri/README.md) is a pinned public research dataset, not a request for personal scans. Keep new contributions synthetic. Reproduce any proposed rendering change independently from the approved source before changing the pixel digest.

## Before opening a pull request

- Describe the task, prior behavior and new result. Include the exact commands you ran and name anything you could not test.
- For UI changes, check narrow and wide screens, keyboard navigation and the empty state. Use synthetic screenshots only. If a capture needs redaction, retake it with a clean fixture instead.
- Do not change the historical archive or receipts to match newer code. Preserve third-party notices and disclose AI-assisted changes that need special review.
- Review your staged diff for logs, local paths, environment files and generated output.

[Issue guidance](SECURITY.md) · [Documentation](docs/README.md) · [License](LICENSE)