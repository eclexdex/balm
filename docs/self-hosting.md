# Plan a private installation

[Home](../README.md) / [Guides](README.md) / Self-hosting

If your goal is to **see BALM**, [try the offline tour](start.md). If you plan to operate a server, start by deciding which system you need. There is no single Compose file for the entire repository.

## Choose the smallest starting point

| Goal | What you need | What it does not start |
| --- | --- | --- |
| Explore the case | A browser and the [offline file](../examples/BALM.html) | Accounts, backends or network services |
| Host the personal workspace | [Portal kit](../portal/deploy/README-DEPLOY.md), Ubuntu 24.04 reference host, Python 3.12, HTTPS | Case services, model endpoints and literature services |
| Test FHIR and DICOM storage | [Case store](../casestore/README.md), Docker with Compose | Portal, identity setup and case workflow |
| Operate the case workflow | [Service configuration](../spine/README.md), storage, service identities and explicit endpoint approvals | A single command will not provision these dependencies |

## Prepare the portal

Use a disposable checkout on a dedicated test host. The following creates a local Python environment and checks the configuration example; it does not start a web server. The install step uses your package index.

```sh
cd portal
python3.12 -m venv .venv
.venv/bin/python -m pip install -r requirements.lock
.venv/bin/python deploy/check_env_example.py --python .venv/bin/python
```

Expect the checker to exit successfully. If it reports missing or reordered names, compare [the example](../portal/deploy/balm.env.example) to [the settings definition](../portal/balm/core/config.py) for the same revision. Stop on a dependency or configuration error. Do not reuse this environment for `acmg-core`.

## Before enabling access

1. **Separate configuration from code.** Choose a private data directory and distinct master and backup keys outside the checkout. Replace sample credentials. Keep recovery material offline.
2. **Set the boundary.** Review the kit’s loopback binding, HTTPS origin, reverse proxy and firewall settings. Do not expose the development server, storage ports or database to the internet.
3. **Map every outbound request.** Model, literature, speech and web lookup destinations depend on configuration. Keep optional services off until you know what they receive, where they run and what they retain. Self-hosting alone does not prevent data leaving a host.
4. **Rehearse with a fictional account.** Verify access isolation, revocation, export and recovery. Restore a backup to a separate test directory and check that you can read it before relying on it.
5. **Read the deployment scripts first.** The [kit](../portal/deploy/) includes system, service and firewall changes. Its operator guide describes a particular environment, not a guarantee that your host is ready.

The offline example is not an installation test. Before handling any real data, perform an independent security, privacy and clinical-use review appropriate to your environment.

[Portal code map](../portal/README.md) · [Security](../SECURITY.md) · [All guides](README.md)