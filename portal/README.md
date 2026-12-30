# BALM portal

[Home](../README.md) / [Architecture](../docs/architecture.md) / Portal

The browser application combines records, imaging, labs and account permissions. [See the screens](../docs/screenshots/README.md) or [run the Lens example](../docs/start.md) before configuring a server.

## Trace a feature

| Feature | Browser | Backend | Tests |
| --- | --- | --- | --- |
| Labs | [Lens](static/lanes/labs/lens.js) | [Reports](balm/lanes/labs/) | [Compare and export](tests/js/labs/lens.test.mjs) |
| Imaging | [Viewer](static/lanes/imaging/viewer-core.js) | [Studies](balm/lanes/imaging/) | [Viewer controls](tests/js/imaging/viewer-core.test.mjs) |
| Timeline | [Page](static/lanes/timeline/page.js) | [Events](balm/core/timeline.py) | [Timeline tests](tests/js/timeline/) |
| Permissions | [Account](static/lanes/account/page.js) | [Consent](balm/core/consent.py) | [Switch state](tests/js/account/native_consent.test.mjs) |

The [browser shell](static/shell/) loads the feature modules. The [web application](balm/core/web.py) assembles server routes. The [production entry point](deploy/asgi.py) validates configuration at startup.

## Local checks

From **this directory** with Node.js 24:

```sh
node --test tests/js/labs/lens.test.mjs
```

Expect zero failures. Running from the repository root instead can break tests that load `static/` relative to the current directory.

For Python tests, use a separate portal environment with `requirements.lock`, `pytest`, `pytest-socket` and `reportlab`. From `portal/`, run `python -B -m pytest --disable-socket --allow-unix-socket -p no:cacheprovider -q tests/core/test_db.py tests/core/test_consent.py`. Local event loops require Unix sockets. This command does not authorize calls to live services.

The Python wheel contains application modules, not the full browser assets or service unit files. Use a complete checkout and the deployment kit for hosting. `bsv-sdk` is a separate dependency with its own license. The shipped model names and deployment IDs in `balm/core/ai.py` are examples, not working credentials. Configure and test your own distinct chat, vision, embedding and reranking identities with synthetic requests; never disable identity checks to get a response.

For display: the [offline MRI strip](../docs/art/mri.png) and [full imaging controls](../docs/screenshots/imaging-viewer.png) can be opened at full size. For retrieval, the Atlas client requires a loopback model endpoint or a local relay. Confirm the relay’s downstream destinations separately.

For the backend, read the [self-hosting checklist](../docs/self-hosting.md) before using the [deployment kit](deploy/README-DEPLOY.md). The portal requires Python 3.12 or newer. Keep it in its own environment: the variant engine also installs a package called `balm`.
