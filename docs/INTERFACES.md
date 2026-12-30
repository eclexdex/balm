# Door and runtime interfaces

[Guides](README.md) / [Case contract](CONTRACT-SPINE.md) / Interfaces

These are route names for reading the source, not commands to run against a live host. Keep service addresses, credentials, sessions and identifiers out of shared artifacts.

## Browser-facing door

- `POST /register` and `GET /me` establish and check session context. Confirm the subject mode before working with records.
- `POST /consent-link` requests a handoff. It is not a signature or a substitute for consent.
- `POST /profile` and `POST /start-interview` prepare collection. The person supplies the answers.
- `POST /case` can refuse provisioning. Never change subject mode or manufacture consent to work around a refusal.
- `GET /status` reports progress. `POST /logout` closes the session.

Check the [implemented handlers](../spine/door/app.py) for request validation and the [case store](../spine/runtime/runtime/casestore.py) for allowed transitions.

## Internal case runtime

`POST /cases` handles creation or advancement. `GET /cases` and `GET /cases/{case_id}` expose case state. Keep these endpoints private; do not rely on obscurity or a client-side check to protect reads. `GET /healthz` establishes liveness, not case readiness. See the [runtime API](../spine/runtime/runtime/api.py).

An agent may report an outstanding decision. It must not author a decision, silently restart a halted run or process a revoked case. See the [agent runbook](RUNBOOK.md).
