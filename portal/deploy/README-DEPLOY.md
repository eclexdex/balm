# Portal deployment, backup and rollback

Reference platform: a dedicated Ubuntu 24.04 host with Python 3.12. Start with the
[self-hosting checklist](../../docs/self-hosting.md). These scripts can modify system
services, networking and storage. Review the configuration first. No deployment,
account access, live transaction or use of real records is authorized by this guide.
Use a separate environment with synthetic data for testing.

Canonical paths

- install.sh installs systemd/, nginx/balm-site.conf.in, fail2ban/, logrotate/.
- deploy.asgi:app is the concrete uvicorn entry. It validates prod Settings
  before create_app opens the DB. There is ONE worker: the app's job dispatcher
  is process-local; two workers are not safe redundancy for queued jobs.
- current -> releases/<commit-prefix>-<manifest-hash-prefix>, atomic os.replace.
  Each release owns .venv; no shared environment is upgraded under old code.
- backup.sh, restore.sh, restore-drill.sh call ops.py.
- This dedicated-target portal profile uses one process, one admitted multipart
  upload, MemoryHigh=2400M, MemoryMax=3G and MemorySwapMax=0. This is reviewed
  headroom, not a measured workload/RSS guarantee; target acceptance must exercise
  real encrypted-handler/downstream uploads before declaring large-load readiness.
  Review aggregate host capacity before using this profile on another machine.
- Portal/anchor/backup units set LimitCORE=0. Disable unencrypted host swap before
  patient use; a memory-only multipart sink does not itself govern host swap or
  crash dumps. Verify effective systemd properties, not only source text.
- Installer's ops copy is non-destructive: destination extras are preserved, not
  silently removed. Only canonical reviewed installed entrypoints are active;
  preserved operator files are not thereby approved release members.

1. Review and build (build machine, no target requests)

  Review the exact file list in deploy/release-paths.txt AND the content diff.
  It is an explicit allowlist, not recursive tar of a working directory.
  Policy additionally rejects paths outside balm/, static/, deploy/, the
  lockfile and manifest metadata; rejects symlinks, traversal, DBs, keys,
  .env, tmp, seats, tests/QA/fixtures, .git and unapproved extensions.
  balm/testing.py is explicitly forbidden even if accidentally re-listed.
  Keep the real deploy/selftest_fixture.py and deploy/app_probe.py for strict
  restore verification; they do not import that QA harness. Branding includes
  only explicit reviewed asset paths, never a recursive wildcard; missing
  approved assets fail the build rather than being replaced by placeholders.

    bash deploy/make-release.sh --out /reviewed/output/balm-release.tar.gz

  Record source_commit, archive .sha256, and embedded RELEASE-MANIFEST.json
  (every file hash/mode). source_commit identifies the baseline; the manifest
  binds the exact potentially dirty reviewed working-tree content. Archive
  metadata/gzip time are deterministic. Do not overwrite/rebuild an approved
  filename. Installer REQUIRES the separately reviewed --sha256 value.

  Offline gates (all generated synthetic data):

    env -u PYTHONPATH PYTHONDONTWRITEBYTECODE=1 .venv/bin/python -m pytest tests/anchor tests/deploy tests/production_ops -q -p no:cacheprovider
    BALM_PYTHON="$PWD/.venv/bin/python" PYTHONDONTWRITEBYTECODE=1 bash deploy/restore-drill.sh --selftest --strict
    .venv/bin/python deploy/check_env_example.py

  Set TMPDIR to an owner-only scratch directory first. shellcheck, if installed,
  and bash -n cover shell syntax; fake-root tests do NOT prove systemd/UFW.

2. Target prerequisites (parent only; NOT executed by workers)

  Provision DNS/TLS, reviewed package/wheel sources and backup storage on the
  dedicated host. Examples only: balm.example.com, 198.51.100.20,
  198.18.0.0/24. No real credentials belong in a release archive or change log.
  This kit does not run certbot. Existing certificate/options/DH files must
  exist before nginx -t; inspect nginx/README-TLS-MERGE.md.

    sudo bash deploy/install.sh --tarball /reviewed/balm-release.tar.gz --sha256 <reviewed-64-hex>

  Existing TLS / pre-provisioned host options (each accepts ONLY 0 or 1):

    sudo env BALM_PRESERVE_NGINX=1 BALM_SKIP_HOST_PACKAGES=1 bash deploy/install.sh --tarball /reviewed/balm-release.tar.gz --sha256 <reviewed-64-hex>

  BALM_PRESERVE_NGINX=1 leaves ALL existing sites-available/sites-enabled files,
  links and targets untouched; it renders only the non-serving merge candidate
  /usr/local/lib/balm-ops/nginx/balm-site.conf.candidate. Candidate symlinks are
  refused. Parent MUST intentionally merge canonical privacy/proxy/rate-limit
  behavior into the existing TLS site before start, keep certificate/renewal/ACME
  extras, prevent duplicate hostnames (including sites named balm vs balm.conf),
  and run nginx -t before the explicit reload. Neutralize existing same-context
  HTTP raw access logs and main raw error logs; adding balm_safe beside a raw log
  does not suppress it. Existing TLS success is not proof of private-log safety.

  BALM_SKIP_HOST_PACKAGES=1 skips ONLY apt update/install, after checking required
  host executables plus python3.12 venv/ensurepip module availability. Missing
  prerequisites fail before layout changes. It does NOT skip release-local pip
  provisioning, prove wheel compatibility, or configure an offline package source;
  parent must bind/configure the staged reviewed wheelhouse separately. Defaults
  remain 0 (original fresh-host package/site behavior). No service is enabled or
  started by these options, and non-destructive ops rsync remains unchanged.

  First install creates /etc/balm/balm.env if absent; reinstallation preserves
  it. Kit defaults allow first layout without a pre-existing config. Installer
  neither enables nor starts BALM units. On upgrade it drains old portal/anchor
  writers before changing current and LEAVES THEM STOPPED for guarded start.
  Reinstalling the same archive selects the same identity; no nested current
  symlink and no timestamp collision. Failed venv builds lack RELEASE-READY and
  are retried, not mistaken for a ready environment. Linux pip/wheel installation
  and service sandbox permissions remain target gates (lockfile pins currently
  have no wheel hashes; parent must bind reviewed wheel artifacts separately).

  Verify root-owned code/units, read-only release code files, release-local
  .venv readiness, current link, /var/lib/balm 0700 balm:balm, /etc/balm 0750
  root:balm, balm.env 0640 root:balm, and root-only backup dirs 0700.

3. Configure and provision keys privately (parent only)

  Edit /etc/balm/balm.env privately. Never paste its contents or generated
  bootstrap links into logs/tickets. Runtime names/order in balm.env.example
  must match the REAL core.cli print-env (check_env_example.py). Unknown kit
  knobs remain comments in the example and defaults in lib/kit-defaults.sh.
  Child CLIs receive exported Settings, not silent defaults from a sudo shell.

  Required prod bind: 127.0.0.1:8700; public_origin https with no path/query.
  Default AI/literature/ASR/TTS/anchor endpoint fields are EMPTY. Parent supplies
  approved local endpoints, explicit host:port allowlist and TLS key paths.
  AI pins (ERRATA E17): text chat chat-model (chat-model-longctx is
  still accepted for chat, so an existing env file keeps starting); vision
  chat-model-longctx. In prod each alias must be answered by one of its own
  gate deployments, the configured model entries listed in `balm/core/ai.py`
  DEPLOYMENT_IDS (ERRATA E34); any other deployment is refused, retried once,
  then fails visibly. When the gate renames or adds a model entry, every reply
  is refused until the list is updated and released: the AI self-check names
  the deployment that answered. One local fallback exists (ERRATA E35): when
  the gate answers a reasoning call (`reasoning-model`) with 429 or 5xx, the
  call is asked once of the pinned text chat model, under the same checks; the
  reply names that model (`model`, `fallback_from`) and both attempts are
  audited. No cloud fallback or
  CDN fetch. Parent must synthetic-probe response.model equality.
  Speech is optional, allowlisted loopback only, retain_audio=0 by default.
  Typed fallback remains usable without a speech engine.

  For the direct nginx topology ONLY, explicitly set
  BALM_FORWARDED_ALLOW_IPS="127.0.0.1". Empty means NO proxy trust; '*' is
  forbidden. nginx overwrites inbound XFF with its socket client, clears
  Forwarded, and does not trust arbitrary upstream proxies/CDNs. uvicorn's
  proxy parsing is OFF so only app opt-in trusted-peer normalization applies.
  If another proxy exists, stop and review the exact chain/CIDRs first.

  Use keygen.sh --master --backup ONCE, or provision through the parent's
  private process. It refuses overwrite. Master: 32 bytes, 0400/0600, readable
  only by balm (normally 0400 balm:balm); backup key: independently generated,
  32 bytes, 0400/0600 root:root. Never place either in data_dir or code releases.
  A backup-key path/inode equal to master is refused. Escrow the master and
  backup keys separately: ordinary backup bundles contain NEITHER key.
  Loss of the master makes wrapped user keys/blobs unreadable after restore.

4. Guarded start and network perimeter (parent only)

    sudo /usr/local/lib/balm-ops/start-services.sh

  Validates Settings/key metadata before ANY enable/start, validates again as
  balm, nginx -t, then enables/starts portal followed by timers. Portal and
  anchor ExecStartPre independently validate; ASGI validates again before DB.
  Linux verification: systemd-analyze verify installed units; is-active portal;
  loopback /api/auth/session must return 401 JSON; /login 200; no dropped lanes.

  nginx owns public TLS 80/443 only. Port 80 uses fixed-domain 308 and ACME.
  TLS proxies to loopback; no permissive CORS, remote assets, or duplicated
  security headers. App is canonical for CSP/HSTS/nosniff/referrer/permissions.
  nginx 429 is internally proxied through app middleware for the SAME headers.
  When the app is down, nginx's own minimal 5xx cannot inherit app headers;
  do not confuse that availability failure with a healthy accepted response.

  Access log stores socket IP, time, CONSTANT login/totp label or [redacted],
  status. NEVER raw request, $uri, query, referrer, user-agent, bodies/passwords,
  invite/reset paths, or health/clinical values. Original URI is used ONLY by
  an allowlisted constant-label map so internal 429 redirects still feed E3
  fail2ban. nginx error logging goes to /dev/null at HTTP and server levels:
  errors otherwise include raw tokens even at critical severity. Inspect ALL
  inherited/global/other-vhost/syslog logs on target; do not add a raw log.
  App/uvicorn raw access logging is disabled. Restrict/rotate the IP-only auth
  log; logrotate/balm and the distro nginx rotation govern separate logs.

    sudo /usr/local/lib/balm-ops/ufw.sh --dry-run
    sudo /usr/local/lib/balm-ops/ufw.sh

  The lockout guard runs BEFORE EVERY firewall mutation. Missing SSH source
  requires explicit --console; an out-of-range SSH source cannot bypass the
  guard with --console. A dedicated-host reset removes stale broad allow
  rules. Public 80/443; SSH 22 ONLY configured narrow CIDRs; no public 8700,
  DB or AI ports. Verify IPv4/IPv6 and console recovery on target before reload.
  Reload fail2ban and verify its constant-route 401/429 filter against the real
  privacy-safe nginx log (app IP logs are hashed; E3 uses nginx socket IPs).

5. Backup, restore and strict drill

  BACKUP_TARGET is a root-only LOCAL OR MOUNTED ABSOLUTE DIRECTORY. Legacy
  host:/path SSH/eval transport is intentionally removed. Parent must mount or
  replicate the encrypted store durably/off-host; a second directory on the
  same disk is NOT disaster recovery. For a different mount path, review the
  backup service ReadWritePaths drop-in and mount dependencies BEFORE start.

    sudo /usr/local/lib/balm-ops/backup.sh
    sudo /usr/local/lib/balm-ops/restore-drill.sh --strict

  Backup locks staging, drains portal/anchor writers, uses SQLite's online
  backup API (committed WAL included), copies/independently verifies EXACT
  audit JSONL and referenced ciphertext blobs, then resumes only previously
  active services. Only the independent snapshot leaves WAL mode. A missing or
  inconsistent mirror fails the backup; no DB-derived mirror is fabricated by
  a backup (the operator's `ops.py mirror-repair` is the only thing that
  rebuilds one). Every stored file is verified as it is copied; one that is
  missing or damaged is recorded in the snapshot and does not stop the backup
  of everything else, but the run ends non-zero. See "When backups stop"
  below for both. One
  immutable snapshot directory contains authenticated BALMBKP2 AES-256-GCM
  encrypted tar + ciphertext checksum manifest. Inside: balm.db, JSONL, blobs,
  per-file hashes. No keys, plaintext clinical blobs, mutable live mirror, or
  bare database publication. Root-only 0700 staging; streaming encryption;
  unauthenticated plaintext is never published. Daily/weekly/monthly retention
  removes whole snapshots, not blobs still needed by historical DBs.

    sudo /usr/local/lib/balm-ops/restore.sh <snapshot-id> --to /root/private-new-restore

  Side-restore refuses existing/symlinked destination. Authenticates ciphertext,
  validates archive paths/membership/hashes, quick_check, independent audit_log
  + mirror verifier, then REAL core CLI audit-verify before installing state.
  Every stored file is decrypted and checked against its row before anything
  is installed; one that fails is never installed ("When backups stop" below
  says when that refuses the restore and when it does not).
  Strict drill also decrypts every referenced blob through real core CLI,
  boots canonical REAL ASGI in-process (no socket/AI calls), checks session/login
  and single headers, and corrupts a real row on a private COPY: independent
  and app verifiers must both reject the actual changed seq. No CLI shim,
  no skipped mutant/empty-blob fake success. Repeat monthly and after changes.

    sudo /usr/local/lib/balm-ops/restore.sh <snapshot-id> --confirm

  Production restore first verifies in private staging, prepares on the SAME
  destination filesystem, stops timers/portal/anchor, moves the WHOLE old
  data dir aside (INCLUDING WAL/SHM/blobs/mirror), then renames verified new
  state into place. No live WAL is unlinked. Rename failure restores the old
  directory. Only previously active services resume. Parent must validate
  Linux ownership, systemd ordering, health and free space. What happens to
  the old directory, to accounts deleted since the snapshot, and to anything
  an interrupted run leaves: see "What backup, restore and drill leave on
  disk" below.
  Legacy BALMBKP1 DB-only backups are not silently upgraded: reconstruct and
  independently verify their matching audit/blob set separately before use.

6. Exact code rollback / release upgrade

  Record the exact old release identity BEFORE upgrade. Do not mutate an old
  release/venv. For schema-changing upgrades take and drill a fresh backup;
  review backward schema compatibility before any code-only rollback.

    sudo /usr/local/lib/balm-ops/rollback.sh --to <exact-release-id> --dry-run
    sudo /usr/local/lib/balm-ops/rollback.sh --to <exact-release-id> --confirm
    sudo /usr/local/lib/balm-ops/start-services.sh

  Rollback verifies target file membership/checksums and target-code config/key
  validation BEFORE stopping writers/atomic current switch. It does NOT guess
  a previous timestamp, auto-downgrade a DB, or silently restart before review.
  Parent verifies selected release+venv, service health, headers and restored
  state. Preflight.sh target HTTPS probes are parent-only and not this worker's
  evidence; the full JS suite is also parent-only (shared port 18802).

7. BSV transport gate (real review, not a mainnet claim)

  Prepare mode is fully local and hourly E5 skips pure anchor.* tails. A later
  user event includes that skipped tail in its next tree. CLI now configures
  master crypto BEFORE core_db.open and uses BALM_DATA_DIR for timer defaults.

  BSV-only license accepted. Live ARC/WoC endpoints, independently verified
  network/UTXO ownership, funding and TLS key custody remain parent-owned.
  There is NO implicit authenticated poster in this kit: the old keyless
  requests.post fallback to arbitrary URLs (with redirect following) is removed.
  Missing endpoints/transport fail closed BEFORE real key read/signing. An
  explicit injected poster is for offline fakes, NOT production authorization.
  Parent must implement/review authenticated allowlisted BSV transport with
  no redirects, bounded responses/timeouts and independent chain confirmation.
  Until then canonical production start requires BALM_ANCHOR_MODE=prepare.
  Tests use generated throwaway keys only; never broadcast or fund fixtures.

  Offline guards: only exact testnet/mainnet, mode-network/key matching,
  HTTPS endpoint origins without credentials/query/fragment, valid bounded
  outpoints, input at most 10,000,000 satoshis, fee rate at most 1000 sat/kB,
  absolute fee at most 1000 satoshis, one owned input, zero-sat OP_RETURN,
  change to the same key, locally computed txid equality. These checks do not
  establish unspentness, miner acceptance, finality or authenticated mainnet
  success. No receipt token can replace those parent gates.
## Release provenance (2026-11-09)
`make-release.sh` builds only from a clean, pushed commit (the project's GitLab repo) and writes
`source_repo` + `source_tag` into `RELEASE-MANIFEST.json`. Flow: commit → push → tag
`prod-YYYYMMDD[-n]` → push tag → `make-release.sh` → install. Never hand-patch `/opt/balm`.

## AI self-check (2026-11-10)
`deploy/ai_selfcheck.py` proves on the server itself that every AI feature works, without signing in
to the portal and without patient data. Run it from a release directory as the service user, after
a deploy and after any change to the gate, the models or `/etc/balm/balm.env`:

    cd /opt/balm/current
    sudo -u balm .venv/bin/python -m deploy.ai_selfcheck --env-file /etc/balm/balm.env

- It reads the portal's env file (gate address, key file, model aliases, literature service,
  environment name), so with `BALM_ENV="prod"` the per-alias deployment check is active.
- The data directory and the master key are replaced by a fresh temporary folder
  (`balm-ai-selfcheck-*` in the system temp folder, or under `--tmp-root`). `/var/lib/balm` and
  `/etc/balm/master.key` are never opened. It refuses to run when that folder would resolve inside
  the real data directory, and it deletes the folder at the end, also on failure or Ctrl-C.
- It builds the application in-process (no listener), creates one synthetic person and one synthetic
  operator in the temporary instance, loads small synthetic records, and calls every feature that
  uses a model or the literature service through the application's own routes and jobs, with the
  real gate, one feature at a time (at most 2 calls in flight). `--list` names them, each with the
  file that makes the call. A test fails when a new caller under `balm/` has no row here.
- Output: one table. Per feature: reached (yes/no), the alias and the gate deployment that
  answered, seconds, tokens, usable (parsed, not empty, not cut off) and, on failure, the
  application's own error code and message, with what the last failing call said in brackets.
  `off` means switched off by the application on this server (Genomics AI in production) or not
  configured (speech); it is not a failure. The gate key is never printed.
- Exit code: 0 no feature failed; 1 at least one failed; 2 refused (bad env file, unsafe temporary
  folder, bad option); 130 interrupted.
- Options: `--only <feature>` (repeat or comma-separate; what it builds on runs too), `--skip-slow`
  (leaves out the full swarm run, which takes 10 to 25 minutes), `--json`, `--keep` (keeps the
  temporary folder and prints its path), `--job-timeout`, `--swarm-timeout`, `--max-inflight`.
- A full run takes 20 to 40 minutes and uses the reasoning model about twenty-five times. It writes
  nothing outside its temporary folder; run it while the portal is up or down.

## One-time timeline sweep (entries whose record was deleted)

Before 2026-11-10 no card removed its timeline entries when a record was deleted. Deletion is fixed going forward;
this command removes the entries left behind by earlier deletions. It reads the database only, prints counts
(never titles), and the portal can stay up.

    sudo /opt/balm/current/.venv/bin/python /usr/local/lib/balm-ops/timeline_sweep.py                    # dry run
    sudo /opt/balm/current/.venv/bin/python /usr/local/lib/balm-ops/timeline_sweep.py --apply --confirm  # remove

Apply is one transaction and writes one audit entry `timeline.orphan_sweep` with the counts. A failed lookup
removes nothing and exits 1. Safe to run again.

## Medication web lookup (2026-11-10)

The Medications card can check a person's medicines against each other. By default it reads only the local
literature service. With the web lookup switched on it also looks the medicines up in public drug-information
sources through the configured search gateway. This feature is off until all three settings below are filled in. Review the destinations for model, voice, literature and other services separately.

Settings (`/etc/balm/balm.env`):

- `BALM_WEBLOOKUP_BASE`: address of the search gateway, for example `http://search-gateway.example.test:8800`.
  No query string.
- `BALM_WEBLOOKUP_TOKEN_FILE`: path of a file holding the gateway's bearer token for this server, for example
  `/etc/balm/weblookup.token` (owner `root:balm`, mode 0640, like the AI key file). The token never goes in the
  env file. It is read on every lookup, so replacing the file needs no restart.
- `BALM_WEBLOOKUP_ALLOWLIST`: the gateway's `host:port`, comma-separated if there are several. This list is
  separate from `BALM_AI_ALLOWLIST` on purpose: an entry there never opens the gateway. If the base address is
  set and its `host:port` is not in this list, the portal refuses to start (`deploy.validate` reports it).

Left unset (the default): nothing leaves the server. The page says "web lookup is not set up on this server"
and the check still runs on the local literature service alone. The same happens when the token file is missing
or empty.

What leaves the server when it is on:

- Only the names of medicines: the ones on the person's list and any they type in to be checked. A name must
  have the shape of a medicine name (letters, at most three digits per word, six words at most) and must not
  contain a word of the person's own name. A name as typed goes only to the name lookup; searches and label
  lookups use the names that lookup confirmed. Searches add only words from a fixed list ("interaction",
  "label", "warning" and similar). Nothing else about the person is sent: no name, date, condition, note or
  record.
- The names go to the gateway (`GET /v1/search`, `POST /v1/fetch`) with the bearer token, and through the
  gateway to public sources: the RxNorm name lookup (rxnav.nlm.nih.gov), official drug labels (api.fda.gov),
  MedlinePlus (connect.medlineplus.gov, medlineplus.gov) and the web search engines the gateway uses. Those
  services receive the names and may keep them. The gateway does not log query text but holds each search in
  memory for up to six hours.
- Every request is written to the audit log before it is sent (`web.search`, `web.fetch`, with the medicine
  names only); if that entry cannot be written, nothing is sent. Answers are kept sealed in the person's own
  account for one day so the same lookup is not repeated.

Who it runs for: only a person who has switched on the consent `meds_web_lookup` ("Look up my medicines in
public drug-information sources", off by default) and who chooses the web check. The check itself also needs
`ai_processing`; the local-only check needs `literature` instead of `meds_web_lookup`. Without the web consent
the person gets the local-only check, and the page says so.

Network: the portal host must be able to reach the gateway's `host:port`. `ufw.sh` allows outgoing connections,
so normally only the gateway's own firewall has to admit the BALM host.

Check it: the AI self-check (above) with `--only meds.interactions` runs the check on two synthetic medicines,
by web lookup when it is set up and locally when it is not. With the lookup on, the two medicine names it uses
(warfarin and aspirin) do go to the gateway and the public sources.

Turn it off:

- For the whole server: empty `BALM_WEBLOOKUP_BASE` (and the other two) in `/etc/balm/balm.env` and restart the
  portal (`systemctl restart balm-portal`). To stop it at once without a restart, remove or empty the token file.
- For one person: they switch off the consent under Account, Consents. A web check already running stops
  before its next lookup and saves no result.

What the outside services have already received cannot be taken back.

## Model-call limits and the Swarm review (2026-11-10)

Two groups of settings in `/etc/balm/balm.env` say how much one model call may ask for and how hard a Swarm
review may work. All are whole numbers, checked when the portal starts (a value outside its range stops the
start with a message naming the setting). A line left out of the file means the default.

**Per-call limits, one pair for each model role.** They restate limits that sit on the gate's model
deployments, not on BALM's key, so they depend on the gate: a value above what the deployment allows only
makes calls fail at the gate. Raise one here after the gate's own limit for that model has been raised;
nothing else in BALM has to change.

| Setting | Default | Range | Depends on (gate, 2026-11-10) |
|---|---|---|---|
| `BALM_AI_CHAT_MAX_OUTPUT_TOKENS` | 32768 | 4000 to 1048576 | text model `chat-model`: 32,768 output tokens |
| `BALM_AI_CHAT_TIMEOUT_S` | 600 | 30 to 7200 | text model: 600 s request timeout (120 s stream timeout) |
| `BALM_AI_VISION_MAX_OUTPUT_TOKENS` | 32768 | 4000 to 1048576 | picture model `chat-model-longctx`: 32,768 output tokens |
| `BALM_AI_VISION_TIMEOUT_S` | 600 | 30 to 7200 | picture model: 600 s request timeout |
| `BALM_AI_REASON_MAX_OUTPUT_TOKENS` | 32768 | 4000 to 1048576 | reasoning model `reasoning-model`: no output cap at the gate |
| `BALM_AI_REASON_TIMEOUT_S` | 600 | 30 to 7200 | reasoning model: 1,800 s timeouts |

The reasoning model already allows more than the default, so `deploy/balm.env.example` sets its pair to
`65536` and `1800`; add those two lines to an existing `/etc/balm/balm.env` to use them. The text and picture
pairs stay at the gate's present ceiling until the gate's operator raises it. Every AI feature follows these
settings: a caller that sets no limit of its own asks for its role's ceiling.

**Swarm review.**

| Setting | Default | Range | What it does |
|---|---|---|---|
| `BALM_SWARM_RUN_TOKENS` | 16000000 | 500000 to 1000000000 | The most tokens (input plus output, as the gate reports them) one review may use. Past it the review stops and says "This review used up its budget". A review of two to four records used 480,000 to 930,000 in the evaluation of 2026-11-10 and took 20 to 45 minutes, most of it waiting on the reasoning model. |
| `BALM_SWARM_MAX_ROUNDS` | 3 | 0 to 6 | The most rounds of deliberation the planner may ask for. A review stops earlier when a round changes nothing. 0 switches the rounds off (the table of explanations is still built once). |
| `BALM_SWARM_REFEREE_RUNS` | 3 | 1 to 5 | How many independent final write-ups are made and compared. 1 means one write-up and nothing to compare. |
| `BALM_SWARM_PARALLEL_CHAT` | 3 | 1 to 3 | Calls in flight at once on the text model, across every review running at that moment. |
| `BALM_SWARM_PARALLEL_REASON` | 3 | 1 to 3 | The same for the reasoning model. |
| `BALM_SWARM_TOURNAMENT_ROWS` | 6 | 0 to 6 | How many of the possible explanations are compared two at a time before the answer is written (every pair twice, in both orders, on the text model: 6 rows are 30 short calls). 0 or 1 switches the comparison off. |

The two parallel settings depend on the gate operator's instruction for the shared machines (at most 3 in
flight on each model); BALM's key itself allows more (24 parallel requests, 10 million tokens a minute), so 3
is the most these settings accept for now. Set both to 1 to make a review call the models one at a time.

The record picker of the Swarm page offers only entries a review can read, decided by the same reading a
review does at its start. An entry of the timeline that is not a record (the account's creation, an earlier
Swarm run) is not offered, and an account with nothing readable is told so and pointed to Records. An
imaging study with no report and no reviewed AI read is offered with the note "done, but no reading on file":
the reviewers are told that it exists (what was scanned and when) and nothing about what it shows. A stored
document that has not been read yet is listed with what to do (open it in Records and press Read).

A review reads every record it was given whole, a long one in pieces: a stored document's text (what the
Records card read out of the file), a visit note, every result of a lab report. One record is read up to
240,000 characters, some sixty pages of a document; past that the review reads the first part, and the
answer, the page and the sheet say that the record was too long to read to its end. That bound is not a
setting.

To make a review lighter on a busy gate without a release: lower `BALM_SWARM_REFEREE_RUNS` to 1 and
`BALM_SWARM_MAX_ROUNDS` to 1, then `systemctl restart balm-portal`. A review that is running when the portal
restarts starts again from the beginning.

## Records reads any document (2026-11-10)

The Records card stores any file a person uploads and, when they ask, reads it into text and into entries
they confirm one by one. It uses only what the server already has; there is nothing to install and no
setting.

- What does the reading: the PDF text layer through `pypdfium2` (in the portal's virtualenv); the host's
  `tesseract` for pages that are pictures and for photos; the Python standard library for text, Markdown,
  CSV, RTF, web pages, e-mail, XML, Word/OpenDocument/Excel/PowerPoint files, health-record exchange files
  (C-CDA) and FHIR; a zip becomes one document per file. No poppler, LibreOffice or ffmpeg is used.
- `tesseract` is found on the service's PATH (Ubuntu package `tesseract-ocr`). Check it with
  `tesseract --version`. Without it the words of a scan or a photo cannot be read on the server; the file
  is still stored, and the person can ask for its pictures to be read by the AI model instead.
- A model is used only for a person who switched on "Let the built-in AI help read my records"
  (`ai_processing`). Storing a file reads nothing and queues nothing; "Read this document" starts one job
  (`records.read`).
- Kept as they are, with the reason shown: old `.doc/.xls/.ppt`, HEIC, locked or damaged PDFs, DICOM (it
  belongs in Imaging), iWork files, other archives, audio and video.
- A report stored here and linked to a scan is read by the Imaging AI read's comparison step, and Advocacy
  stops listing that scan's report as missing.
- Self-check rows: `records.read_document`, `records.read_as_labs`, `records.read_picture`.

## The Ask card (2026-11-10)

"Ask" answers a question a person types from their own records only, with every sentence tied to the record
it came from. It is a new card on the Understanding shelf, straight after Swarm review. An account that
saved its home page before this release gets the card there at the first start of the release; nobody has to
add it. There is no setting.

- It needs three of the person's permissions: storage, "Let the built-in AI help read my records"
  (`ai_processing`) and "Run a Swarm review of my records" (`swarm`, the permission under which a card reads
  across the other cards). The page names the one that is missing.
- One question is one call to the text model (audit `ai.call`, purpose `ask.answer`). Finding the passages
  is done on the server without a model. A question that describes an emergency shows the emergency notice
  first, with no model and no permission needed.
- A sentence the records do not support is dropped; if nothing is left the answer is "Your records here do
  not say." Questions asking for a diagnosis or for advice are declined.
- Questions and answers are kept sealed per person (table `ask_turns`), are in the account export
  (`ask/history.txt`) and go with the account.
- Self-check row: `ask`.

## The case runtime and the doctor sheet (2026-11-10)

A case now checks its nine steps against what the other cards hold each time it is read, and says where it
stands and what is next: on the case itself, on the list of cases and on the Cases tile of the home page.
Reading never writes anything and never starts a model; what BALM offers to do happens only when the person
presses it. There is no setting and no change to the database layout.

- The doctor sheet is put together from the case without a model. Each line says where it came from (your
  words, your records, or AI) and can be edited, taken off or put back while the sheet is a draft.
- One optional step uses a model: "shorter wording" on a draft sheet. It needs `ai_processing` and `swarm`,
  makes one call to the text model (purpose `case_sheet_wording`) with record lines only, and a rewrite that
  adds a word or a number, drops one that matters, or turns a "no" around is refused.
- A link beside a record, on a case or under an answer on the Ask card, opens that record in its own card.
- Self-check row: `case.sheet_wording`.

## Private Conversations (disabled unless explicitly configured)

The private appointment panel lives in Interview. It is not the `experiments` app. Leave
`BALM_CONVERSATIONS_CONFIG` empty to disable it. When enabled, supply an absolute path to a
protected JSON file with `tenant`, `origin` (HTTPS Commons portal origin), `endpoint` (private
HTTPS IP and explicit port), `ca`, `cert`, `key` (absolute protected file paths), `peer_sha256`
(lowercase SHA-256 of the server leaf certificate DER). Use a dedicated private CA and distinct
client/server identities. The client key must be accessible only to the service user. Do not
put file contents, link codes, passwords, or certificate material in this repo. Changing the
issuer or rotating a pin may require re-pairing; disconnect both sides first. No service link
is automatically allowed by installing this release. The authenticated service is not an
ordinary portal URL. No other tenant or existing authorization keys may be reused.

On Commons, provision matching tenant and TLS settings only for the intended portal. No public
proxy route for the exchange. BALM connects only to approved loopback speech adapters. Disable audio retention.
For scheduled interviews only, `BALM_INTERVIEW_SPEECH_BASE` (empty by default) selects a separate
local adapter using an explicitly allowlisted, dedicated high port on 127.0.0.1. Its recognition
processor is the voice host within the protected subnet. Never point onboarding, Ask, or the global
ASR/TTS settings at that adapter. The voice-host notice and matching `socii-v1` per-answer permission
are required before using it. Keep it disabled without an independently verified, encrypted,
restricted service identity, memory-only one-clip processing, body-free logs and no fallback to
shared multipart upload or disk. A local address alone proves nothing about the next hop.
The test harness and operator SSH login are not production credentials or deployment tooling.
For ordinary same-host speech only:
Set `BALM_TTS_BASE` and `BALM_ASR_BASE` with their matching loopback host:port allowlist entries
only after installing vetted engines. The optional `deploy/voice/tts_server.py` runs the separate
system eSpeak NG binary with stock English (no cloning); `BALM_TTS_BIN` can name the executable.
The executable, its voice data, ASR libraries, and model files are *not* shipped with the archive.
For software or weights redistribution include the appropriate upstream license notices and
source as applicable. Reference: https://github.com/espeak-ng/espeak-ng#license-information and
https://huggingface.co/Systran/faster-whisper-base.en. eSpeak NG is GPLv3 or later; the English
Whisper base.en conversion is MIT. Do not substitute a noncommercial or personal voice.

Check the private calendar with two temporary accounts, verify withdrawal and receipt recovery
across restart, and exercise the local adapters with artificial audio before any tenant access.
Use one application worker for active volatile turns. Expired drafts are never replayed. The
kill switch is to disable the private listener and portal mode and clear the BALM feature
configuration via the approved change procedure. Preserve the encrypted account data; never
restore an older database merely to disable the feature. Rehearse rollback with new account
records and confirm export/deletion support before reverting application code.

## Speech to text (2026-11-10)

The onboarding interview and the Interview card can take a spoken answer: the person presses a microphone
button, talks, and the words appear in the answer box to edit before sending. The browser records plain WAV
(mono, 16 kHz, 16-bit) and sends it to BALM's own route. BALM hands it to a speech service on this server, on
127.0.0.1. Nothing goes to any outside service, and nothing here needs ffmpeg.

It is optional and off until the steps below are done. Without it the pages show no microphone and typing
works as before.

What runs: `deploy/voice/asr_server.py`, a small adapter in front of a local speech model. It listens on
127.0.0.1 only, accepts only a WAV within its limits, keeps audio in memory (it never writes a clip to disk),
logs no transcript text, and transcribes one clip at a time (two more may wait; beyond that the person is told
to try again). The model runtime is `faster-whisper` (CTranslate2) on the CPU in int8. The adapter also works
with the `whisper.cpp` command-line program if that is what is installed (see the end of this section).

The server installs offline, so the runtime and the model are copied onto it from another machine.

1. On a machine with internet access, collect the wheels. Use the same system as the server (Ubuntu 24.04,
   Python 3.12, same CPU type, check with `uname -m`), so pip picks the right builds:

       python3.12 -m pip download faster-whisper --only-binary=:all: -d balm-asr-wheels

   From a different system, add the target to the same command (for an Intel/AMD server:
   `--platform manylinux2014_x86_64 --python-version 3.12 --implementation cp --abi cp312`; for an ARM server
   use `manylinux2014_aarch64`). The folder then holds `faster-whisper` and everything it depends on. Expect at
   least `faster_whisper`, `ctranslate2`, `tokenizers`, `huggingface_hub`, `onnxruntime`, `av`, `numpy` and
   `tqdm`, plus their own dependencies. Copy the whole folder; do not pick wheels by hand.

2. On the same machine, get a model in CTranslate2 form. `base.en` is the default; `small.en` is more accurate
   and slower. The published conversions are the `Systran/faster-whisper-<name>` repositories. A model is one
   folder with these files:

       base.en/
         model.bin
         config.json
         tokenizer.json
         vocabulary.txt        (some models ship vocabulary.json instead; either is accepted)

3. Copy both to the server and put them in place:

       sudo install -d -m 0755 /opt/balm-asr /opt/balm-asr/models
       sudo cp -r balm-asr-wheels /opt/balm-asr/wheels
       sudo cp -r base.en /opt/balm-asr/models/base.en
       sudo python3 -m venv /opt/balm-asr/venv
       sudo /opt/balm-asr/venv/bin/pip install --no-index --find-links /opt/balm-asr/wheels faster-whisper
       sudo chown -R root:root /opt/balm-asr && sudo chmod -R a+rX,go-w /opt/balm-asr

   This is a separate virtualenv on purpose: the portal's own virtualenv is not touched and gets no new
   dependency. The layout the adapter expects is `/opt/balm-asr/models/<model name>/` with the four files.

4. Ask the adapter what it found. It names each runtime and model in plain words, and what is missing:

       sudo -u balm /opt/balm-asr/venv/bin/python /opt/balm/current/deploy/voice/asr_server.py --check

5. Install and start the unit (install.sh does not do this):

       sudo install -m 0644 /opt/balm/current/deploy/systemd/balm-asr.service /etc/systemd/system/
       sudo systemctl daemon-reload
       sudo systemctl enable --now balm-asr
       curl -fsS http://127.0.0.1:8711/health        # one line: {"ok": true, "backend": "faster_whisper", ...}

   At start it loads the model and runs one second of silence through it, so the first person does not wait
   for the load. `journalctl -u balm-asr` shows what it loaded and, per clip, only the outcome, the clip
   length and the time taken. The unit runs as `balm` but cannot see `/var/lib/balm` or `/etc/balm`, and can
   reach 127.0.0.1 only.

6. Tell the portal. In `/etc/balm/balm.env`:

       BALM_ASR_BASE="http://127.0.0.1:8711"
       BALM_AI_ALLOWLIST="<what is there now>,127.0.0.1:8711"
       BALM_ONBOARD_RETAIN_AUDIO="0"

   then `sudo systemctl restart balm-portal`. The portal refuses to start if the speech address is not a
   loopback address or is missing from the allowlist. With the address set, the portal lets its own pages ask
   for the microphone (`Permissions-Policy: microphone=(self)`); the browser still asks the person each time
   it is first used. Check it end to end:

       cd /opt/balm/current && sudo -u balm .venv/bin/python -m deploy.ai_selfcheck --env-file /etc/balm/balm.env --only speech

   (`tts: not_configured` is expected unless the optional speaker below is provisioned.)

Who sees the microphone: a signed-in person who has switched on "Let the built-in AI help read my records"
(the `ai_processing` consent; onboarding now asks for it before the questions). Anyone else sees one line
saying typing works, or nothing.

Keeping recordings: with `BALM_ONBOARD_RETAIN_AUDIO="0"` (the default) a recording is dropped as soon as it has
been turned into words, and the page says so. With `"1"` the page shows a tick box, off by default; only a
recording made with the box ticked is kept, encrypted, in that person's account. The adapter itself never keeps
audio in either case.

The adapter's own settings are optional. The defaults match the layout above. To change one, create
`/etc/balm/asr.env` (root:root, 0644; it holds no secret) and `sudo systemctl restart balm-asr`:

| Setting | Default | Meaning |
|---|---|---|
| `BALM_ASR_PORT` | `8711` | Port on 127.0.0.1. If changed, change `BALM_ASR_BASE` and the allowlist entry too. |
| `BALM_ASR_HOST` | `127.0.0.1` | Must be a loopback address; anything else is refused at start. |
| `BALM_ASR_BACKEND` | `auto` | `auto`, `faster_whisper` or `whisper_cpp`. `auto` takes the first that is usable, in that order. |
| `BALM_ASR_MODEL_DIR` | `/opt/balm-asr/models` | Where model folders live. |
| `BALM_ASR_MODEL` | `base.en` | The model's name: the folder name under the model directory. |
| `BALM_ASR_COMPUTE_TYPE` | `int8` | CTranslate2 compute type. |
| `BALM_ASR_THREADS` | CPUs, at most 4 | Threads for one transcription. |
| `BALM_ASR_LANGUAGE` | `en` | Language when the request names none (BALM sends `en`). |
| `BALM_ASR_MAX_SECONDS` | `30` | Longest clip accepted. BALM's pages stop a recording at 20 seconds. |
| `BALM_ASR_QUEUE` | `2` | How many clips may wait behind the one being transcribed. |
| `BALM_ASR_QUEUE_WAIT_S` | `8` | How long a waiting clip waits before the person is told to try again. |

After a release that changes the adapter: `sudo systemctl restart balm-asr`. To switch speech off: empty
`BALM_ASR_BASE`, remove its allowlist entry, restart the portal, and `sudo systemctl disable --now balm-asr`.

Using whisper.cpp instead: put the program on the server (it must accept audio on standard input, `-f -`),
put the model at `/opt/balm-asr/models/ggml-<model name>.bin`, create the virtualenv as in step 3 without the
pip line, and set `BALM_ASR_WHISPER_CPP_BIN=/path/to/whisper-cli` (and `BALM_ASR_BACKEND=whisper_cpp`) in
`/etc/balm/asr.env`. Steps 4 to 6 are the same. The adapter sets `BALM_ASR_TIMEOUT_S` (default 20) as the
limit for one run of the program.

Not verified on this kit's build machine: no speech runtime or model was installed there, so the adapter was
tested with stand-ins for both runtimes (the call into `faster-whisper` and the `whisper.cpp` command line are
checked for shape, not run against a real model). Step 4 and the health check in step 5 are the first real
proof on the server.

## What backup, restore and drill leave on disk (2026-11-10)

Nothing unencrypted is meant to outlive the command that made it. The commands below run as root from
`/usr/local/lib/balm-ops`.

- **Stale staging.** A backup copies the database into root-only staging (`BALM_BACKUP_ROOT`) before it is
  encrypted, and a restore decrypts a snapshot there. Each removes its work when it ends, also when it is
  stopped (`systemctl stop`, a hang-up, Ctrl-C). A run that is killed outright cannot. So every backup,
  restore and drill first removes what such a run left (`backup-*`, `restore-*`, `.restore-*`, `.publish-*`,
  and `drill-*` folders when no drill is running), and `backup.sh`, `restore.sh` and `restore-drill.sh` sweep
  at once when their worker dies. What remains possible: after a power cut in the middle of a backup the
  copy stays until the next backup starts (nightly at 02:30, or soon after boot when a run was missed) or
  until you run `ops.py sweep`. A sweep that cannot remove something says `SWEEP INCOMPLETE` and the command
  exits 1.
- **The data directory a production restore replaces** is moved into staging as
  `pre-restore-<UTC time>-<random>` (or left beside the data directory under that name when staging is on
  another filesystem) and kept for `BALM_PRE_RESTORE_KEEP_HOURS`, default 72, as a way back. The next backup
  after that time removes it. `0` removes it as soon as the restore has finished. To remove it now:

      sudo /opt/balm/current/.venv/bin/python /usr/local/lib/balm-ops/ops.py sweep --expire-now

  To go back to it instead: stop the portal and timers, move the current data directory away, move the
  `pre-restore-…` directory back to `/var/lib/balm`, `chown -R balm:balm` it, start the services.
- **Accounts deleted after the snapshot.** A snapshot taken before someone deleted their account still holds
  that account. Every restore (production, `--to`, and the drill) deletes such accounts again in the restored
  copy before it is installed: the cards' own clean-up, the core rows, the key. It knows them from a ledger
  of deletions, account ids and times only: the table `user_shredded` of the database being replaced, plus
  `deletions.enc` in the backup store, which every backup updates and which is sealed under the backup key
  like the snapshots. Each re-deletion is one audit entry under that account, `account.delete_reapplied`.
  If the ledger in the store fails authentication, restore and backup stop: restore it from the off-host
  copy of the store. If the database being replaced cannot be read (it is damaged, which may be why you are
  restoring), the restore stops too, because deletions made since the last backup are only recorded there;
  `restore.sh <id> --confirm --skip-live-deletions` goes on with the store's ledger alone and warns that an
  account deleted since the last backup may come back. Copy `deletions.enc` off the host together with the
  snapshots: a restore on a new host has nothing else to go by.
- **A side restore** (`restore.sh <id> --to DIR`) leaves an unencrypted copy at `DIR` by design. It prints
  a reminder; remove the directory when you are done with it.
- **The drill** removes everything it wrote, pass or fail. It has no `--keep` any more.

## When backups stop: damaged stored files, the audit mirror, the health probe (2026-11-22)

Three things used to go wrong without anyone being told: one damaged stored file made every later snapshot
impossible to restore while every nightly backup said OK; a failed write to the audit mirror made every later
backup refuse to run; and nothing looked at whether backups were still being made. The commands below run as
root. `ops.py` run by hand does not read `/etc/balm/balm.env` (the `.sh` wrappers do): if that file moves
`BALM_DATA_DIR`, `BALM_BACKUP_ROOT` or `BACKUP_TARGET` away from their defaults, export the same values first.

**What a backup checks.** Every stored file is copied and then verified the way a restore verifies it: it is
decrypted in pieces (its size does not matter), authenticated, and its size and checksum are compared with its
row. The portal is already serving again while this runs. A file that is missing, cannot be read or does not
verify does not stop the backup of everything else:

- the snapshot is written; inside, it records which files were not sound (their ids and one of the words
  `missing`, `unreadable`, `damaged`, `nokey`; never a name or anything of the content). The bytes that could be
  copied stay inside the encrypted snapshot: a backup throws nothing away on a verdict;
- the run prints one line, `BACKUP INCOMPLETE: 1 of 214 stored files (1 account) cannot be restored from this
  snapshot …`, and ends non-zero, so `balm-backup.service` shows as failed and the health probe fails;
- the ids are in `/var/backups/balm/last-backup.json` (root only), under `damaged`.

If the files cannot be checked at all (the backup service cannot read the master key, for example) the
snapshot is still written, the line is `BACKUP NOT VERIFIED`, and the run ends non-zero. Retention is not
changed by any of this: old snapshots are removed on the usual schedule, so act on a damaged file within the
week, while a daily snapshot from before the damage still exists.

**What to do about a damaged stored file.** The row is in the database; the file on disk is gone or wrong.

1. Find the newest snapshot that still holds it intact: `restore.sh <older snapshot> --to /root/look` (a side
   restore). If that snapshot's copy of the file is damaged too, the restore says so (it is refused, or it
   ends `RESTORED WITH LOSS` and lists the id in `/root/look/MISSING-FILES.json`): try an older one.
2. Stop the portal, copy the one file back, start the portal:

       sudo systemctl stop balm-portal
       sudo install -o balm -g balm -m 0600 /root/look/blobs/ab/cd/<id>.bin /var/lib/balm/blobs/ab/cd/<id>.bin
       sudo systemctl start balm-portal
       sudo rm -rf /root/look

   (`ab/cd` are the first four characters of the id.) Run `backup.sh`; it must end with no `BACKUP INCOMPLETE`.
3. If no snapshot holds it, the file is lost. The person sees a record whose file cannot be opened. Deleting
   that record in its card removes the row (not checked for every card in this release); until then every
   nightly backup reports it. Nothing in the kit deletes a row, and nothing tells the person.

**What a restore does with damaged files.** Every stored file of the snapshot is verified before anything is
installed, and a file that fails is never installed.

- If the snapshot recorded the file as not sound when it was taken, the restore goes on without it and says so:
  `RESTORED WITH LOSS: 2 stored files of 1 account are MISSING from the restored data (…)`.
- If the snapshot did not record it (snapshots taken before this release recorded nothing; or the backup store
  itself has gone bad), the restore is refused, `RESTORE REFUSED: …`, and nothing is changed. To restore
  everything else: the same command with `--without-damaged-files`.
- Either way the restored data directory holds `MISSING-FILES.json`: the ids of the files it went without and
  why. Their rows are still in the database, so the portal answers "not found" for them and the next backup
  reports them. No restore leaves a file out without saying so.
- The wrong master key is not a damaged file: when the key opens none of the snapshot's accounts the restore is
  refused whatever option is given.
- A stored file of a disabled account is verified like any other. (Before this release one disabled account
  with a stored file made every restore refuse.)

`restore-drill.sh` restores the same way and takes the same option. When files are missing it still runs all
its checks on what was restored, ends with `DRILL: THE SNAPSHOT RESTORES, WITH LOSS: …` in place of `DRILL
PASS`, and exits 1.

**The audit mirror.** Every audit entry is a row in the database and a line in
`/var/lib/balm/audit/audit-YYYYMMDD.jsonl`. The line is now written, synced to disk and its file closed before
the row is inserted. If the line cannot be written (full disk) the audit entry fails and so does the action
that needed it: the person sees an error, and nothing is recorded half. The two can still come apart the other
way round: a line is on disk and its row is never committed, because the action failed later, the commit
failed, or the portal was killed at that moment (a power cut can do either). Both verifiers then report it,
nothing repairs it silently, and the next backup refuses with `BACKUP REFUSED: the audit trail's mirror files
and the database do not agree`. To see what differs and to put it right:

    cd /usr/local/lib/balm-ops
    sudo /opt/balm/current/.venv/bin/python ops.py mirror-repair              # says what differs; changes nothing; exit 1 when they differ
    sudo /opt/balm/current/.venv/bin/python ops.py mirror-repair --confirm    # stops the portal for a moment and rebuilds the mirror

It only rebuilds from a database whose own hash chain verifies; if that fails it refuses and nothing in the kit
repairs it. It says how many entries had no line and how many lines had no entry, and keeps the mirror it
replaced, whole, in `/var/backups/balm/mirror-before-repair-<time>-<random>/`: lines the database does not have
exist nowhere else, so look at them before removing that folder (nothing removes it for you). Then run
`backup.sh`. The repair is not itself written to the audit trail; the kept folder and the journal are its
record. Run without `--confirm` while the portal is busy it can report one line too many (an entry being
written at that instant); run it again.

**The health probe.** `health-check.sh` (every five minutes, `balm-health.service`) now also fails when:

- the newest snapshot in the store is older than 26 hours (`BALM_BACKUP_MAX_AGE_HOURS` in `/etc/balm/balm.env`
  changes the limit): `FAIL the newest backup snapshot is 31 hours old (the limit is 26 hours): backups have
  stopped`; or there is no snapshot, or the store cannot be read (not mounted);
- the last backup run failed, with the reason in words: stored files missing or damaged (with the count), files
  not verified, the mirror and the database disagree, stale work files, stopped, killed; or a run started more
  than three hours ago and never finished.

It reads two directory listings and `/var/backups/balm/last-backup.json`, which every backup run writes
(started, finished, outcome, snapshot id, ids of damaged files); it needs no key and writes nothing. Until the
first backup of this release has run there is no such file and only the age of the newest snapshot is checked.

**What reaches a person when the probe fails: today, nothing.** The probe and the backup write to the journal
and leave their unit in the failed state. Somebody has to look: `systemctl --failed`, `systemctl status
balm-health balm-backup`, `journalctl -u balm-health -n 30`. The kit has no notification channel and does not
pretend to one. The smallest honest way to be told is systemd's own hook, set up by the operator with a way of
sending that already works on the host:

    # /etc/systemd/system/balm-health.service.d/alert.conf  and the same for balm-backup.service
    [Unit]
    OnFailure=balm-alert@%n.service

    # /etc/systemd/system/balm-alert@.service
    [Unit]
    Description=Tell the operator that %i failed
    [Service]
    Type=oneshot
    ExecStart=/usr/local/sbin/balm-alert %i

`/usr/local/sbin/balm-alert` is yours to write: it gets the unit's name and sends one message by whatever the
host can really send with (a mail relay the host is allowed to use, or an HTTPS call to a service you run;
`ufw.sh` allows outgoing connections). It should send `systemctl status <unit>` output only, which holds the
OK/FAIL lines and no record content, and it should not send again for the same unit within an hour or so: the
probe runs every five minutes and fails every time until the cause is gone. Then `systemctl daemon-reload`, and
test it: `systemctl start balm-alert@balm-health.service`. None of this is installed or tested by the kit.

## Account recovery when everything is lost (2026-11-10)

How a person gets back in, from least to most drastic:

1. They forgot the password but have their authenticator or a recovery code: an administrator issues a
   reset link (admin page, "Reset-password link"). The link opens `/reset/<token>`; the new password is only
   saved together with the person's authenticator code or a recovery code. The link alone opens nothing, so
   it is safe that the administrator sees it. It is written in the person's access history with the
   administrator's name.
2. They lost the authenticator but have a recovery code: they sign in with it ("Lost your phone? Use a
   recovery code"), tick "I no longer have my authenticator app", and set up a new one with their password
   and one more recovery code. No administrator is involved. An administrator can no longer reset somebody's
   authenticator.
3. They lost the password, the authenticator AND the recovery codes: only the operator of this server can
   help, on the host. Make sure it is really them first (in person, or a call to a number you already had):
   whoever receives the link below owns the account.

       sudo /usr/local/lib/balm-ops/account-recover.sh --email person@example.org            # dry run
       sudo /usr/local/lib/balm-ops/account-recover.sh --email person@example.org --confirm

   With `--confirm` the account's password, authenticator secret and recovery codes stop working, every
   device is signed out, every older link ends, and one link is printed (single use, 24 hours; `--hours N`,
   1 to 168). Give it to the person yourself. They choose a new password with it; their next sign-in sets up
   a new authenticator and shows new recovery codes. The portal can stay up. Records are not read or changed.
   The account's access history gets the entry `operator.account_recovery`, and the person is shown a notice
   at their next sign-in until they press "I have read this". A disabled account is refused: an
   administrator enables it first. Nothing in the portal can start this; there is no HTTP route for it.

## Encryption to the model and literature services (2026-11-10)

`BALM_REQUIRE_HTTPS_EGRESS` (default `0`). With `1` the portal refuses to start with, and refuses to call,
a model, literature, web-lookup or anchor address that is not `https://`, unless the address is on this
machine (`127.0.0.1`, `localhost`, `::1`). Leave it at `0` until the gateway and the literature service have
TLS or a private tunnel in front of them; setting it earlier stops the portal at start with the name of the
setting that is still `http://`.

While it is `0` and an address is plain http on another machine, that is said in words in three places:
`health-check.sh` prints a `WARN` line on every run (the journal of `balm-health.service`; it is not a
failure), the admin page's Health tab shows "Network encryption: NOT encrypted" with one sentence per
address, and `ai_selfcheck` ends with `WARNING:` lines. Once TLS is in place: change the addresses to
`https://…` (and the allowlist entries to the new ports), set `BALM_REQUIRE_HTTPS_EGRESS="1"`, restart the
portal, and check that the three places are quiet.

## Web server: other host names (2026-11-10)

`nginx/balm-site.conf.in` now has a default block for each port. A request that names any other host, or
none (address scanners), gets no answer: port 80 closes the connection, and on 443 the TLS handshake is
refused before the certificate is shown. What is logged does not change (address, time, a constant label,
status); such requests appear with status 444 on port 80 and not at all on 443, where no request is made.
On a host where nginx is merged by hand (`BALM_PRESERVE_NGINX=1`), copy the two blocks from the generated
candidate into the live site, run `nginx -t`, then reload. If `nginx -t` reports a duplicate default server,
another enabled site already declares one for that port: disable that site (on Ubuntu,
`/etc/nginx/sites-enabled/default`).
