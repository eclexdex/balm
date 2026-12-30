# Privacy and security

[Home](README.md) / Privacy and security

## Report a vulnerability privately

Do not put security details in a public issue, discussion, commit or pull request. If the repository offers **Security → Report a vulnerability**, use that private channel. Otherwise contact a maintainer through an established private channel. If none is available, ask only for a private reporting channel, without describing the issue.

Send the affected revision, component, expected boundary, observed behavior and a minimal synthetic reproduction. Do not include credentials, medical records, recovery codes, live endpoints, raw logs or unredacted screenshots. No response time or release support window is promised.

## Keep real records out of the repository

Use invented fixtures only. Names can appear in image pixels, PDF text layers, filenames, exported JSON, DICOM tags, browser tabs and terminal history. Changing a display name does not anonymize a case.

If sensitive material was shared, stop distributing it. Notify the responsible operator privately and revoke exposed credentials. Deleting a file in a later commit does not remove earlier copies from Git history, clones or caches.

## Before running a service

Use isolated test data and separate keys. Check outbound model, literature, voice and lookup destinations before enabling them. Verify backups and access restrictions for your own deployment. See the [self-hosting checklist](docs/self-hosting.md).
