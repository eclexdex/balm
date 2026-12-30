# Case storage

[Home](../README.md) / [Architecture](../docs/architecture.md) / Case storage

Medplum holds structured FHIR resources. See the [bootstrap code](fhir_bootstrap.py) for how it is initialized. Orthanc stores DICOM imaging studies. The [Compose definition](docker-compose.yml) sets up the local storage stack, including PostgreSQL. It does not start the personal portal.

## Inspect without starting containers

From this directory with Docker Compose v2:

```sh
docker compose -f docker-compose.yml config --services
```

Expect a list of service names, not a running application. If the command cannot resolve a file or variable, check the Compose definition and your local configuration before proceeding. Avoid sharing the fully expanded configuration: it can contain secrets.

## Keep the test boundary intact

- Treat bootstrap settings as examples for an isolated synthetic environment. Replace defaults before any shared deployment.
- Preserve loopback bindings. Review volume paths and ownership before starting containers.
- A valid database connection does not establish permission to retrieve a particular study. Test access with two fictional accounts.
- DICOM metadata and the pixels themselves can identify a person. Use generated fixtures, never scans from an actual case.

[Imaging walkthrough](../docs/screenshots/README.md#imaging) · [Case services](../spine/README.md) · [Security](../SECURITY.md)
