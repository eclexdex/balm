# Genomics/labs production storage and ingestion contract

This code is offline-tested with synthetic data only. This note is not deployment
approval. Parent review, frozen-tree integration and production operations remain
outside the DATA worker.

## At rest and migration

Genomics SQL versions 1–8 are retained unchanged. Version 9 adds sealed payloads
and per-user equality-search tags; version 10 prevents new writes from repopulating
legacy clinical columns. Old columns remain as empty compatibility placeholders.
All genomic coordinates, alleles, genotypes, HGVS, gene/rsID strings and annotations
are sealed together under the owner's existing UserKey. Variant AAD binds kind,
owner, numeric row id and file id. File names, sample selections, parse metadata,
RNA names/units/samples/warnings and comparison sample groups are also sealed with
kind/owner/row AAD. Blob content remains encrypted by the core BlobStore.

Equality tags are purpose-separated, truncated 128-bit HMACs with a random per-user
index key sealed by that user's UDK. They permit indexed exact gene, impact,
zygosity and significance filtering without a public-dictionary hash of clinical
values. They reveal equality/frequency within a user's field; they do not conceal
row counts, ownership, timestamps, kinds or states. This is an explicit search
tradeoff, not a claim of oblivious storage. Numeric VAF range filtering decrypts
matching rows with a two-second work budget; it returns genomics_query_budget
rather than silently truncating totals. PGx candidate collection is likewise
bounded (two seconds / 100,000 candidates). Variant pagination/export order is now
stable ingestion/id order, not plaintext chromosome/position order.

Labs SQL version 4 blocks plaintext panel writes. The redundant panel column is
NULL; display/export labels come from the existing UDK-sealed fact payload.
Deterministic analyte, unit, normalization and coding APIs are unchanged.

Both lanes' on_startup hooks backfill in a transaction using the existing keyring.
They refuse missing/shredded legacy keys, malformed metadata, corrupt labs
ciphertext and conflicting legacy panel labels without dropping source records.
Row ids and clinical content are retained. Re-running completed backfills does
not reseal rows. secure_delete clears old cells/index entries, and a checked
wal_checkpoint(TRUNCATE) clears historical plaintext WAL frames. A busy checkpoint
or failed backfill aborts startup; resolve the blocker and retry, do not bypass it.
Core must finish lane startup hooks before starting queued jobs.

Old external backups are NOT rewritten by an application migration. The parent
must handle retention/rotation of any pre-hardening backup separately. Tests only
generate fresh synthetic historical databases; they never copy an operator DB.

## Deletion and consent

Lane.on_user_delete physically removes all genomics/labs rows, including per-user
index-key rows, not merely access to ciphertext. Core serializes deletion against
job claims: running work returns deletion_busy; a cleanup-hook failure rolls back
all lane cleanup before any UDK shred. Late lane writes require an active,
unshredded account and an extant owned parent file/report. Owner/admin access to
foreign records remains 404, indistinguishable from missing records.

Uploads require store consent before lane parsing/persistence. Jobs re-check store
consent before clinical blob decryption. Labs AI explanation checks ownership,
then AI/literature consent, then decrypts the fact; the pure explanation engine
also retains its own consent guards. No lane calls an AI/literature service outside
the core interface; tests use only the existing scripted fakes.

## Ingestion limits

One cumulative WorkBudget is shared across sniffing, gzip expansion, parsing,
annotation and batch writes. Defaults apply to plain and compressed VCF, MAF,
23andMe, AncestryDNA, FASTA and FASTQ, including concatenated gzip members:

- decompressed bytes read: 2 GiB (sniffing/re-reads count as work);
- physical input lines: 12,000,000, including ignored/header/malformed lines;
- yielded records/ALT alleles: 10,000,000;
- one physical line: 4 MiB;
- elapsed work: 480 seconds, cooperatively checked between bounded reads/records
  and writes. This is not an OS-level preemptive deadline.

RNA matrix ingestion additionally caps expanded text at 64 MiB, parsed rows at
250,000, cells at 2,000,000 and sample columns at 4,096. It supports the same gzip
reader without materializing the full expansion before applying limits.

Errors carry stable genomics_byte_budget, genomics_row_budget,
genomics_line_budget, genomics_time_budget, genomics_cell_budget or
genomics_upload_budget codes. Async failures retain a sealed file error_code;
partial variant batches are removed. RNA rejection occurs before dataset/blob
persistence. Failed original uploads remain encrypted and owner-deletable.

Pure parsing APIs remain available, with optional explicit WorkBudget parameters.
Database-writing ingest calls require a UDK/index key and owned active parent;
there is no plaintext-storage fallback for library callers.

The existing synthetic performance test exercises streaming parse, annotation,
sealing and SQLite insertion, with a local reference intentionally unavailable.
It uses one decrypted source bytes object and an ephemeral synthetic UDK; UDK
wrapping/blob decryption, a populated production reference, real clinical data and
concurrent production throughput are not benchmarked by that isolated RSS gate.

## The other lanes (security review H5, 2026-11-10)

The same rule now holds for every other lane that stores something about a
person's care (Records, Labs, Medications, Visits, Imaging, Insights, Watch,
Advocacy, Library, Cases) and for the core timeline: no clinical fact, code,
date, name or reference from outside is a plain column. The shared pieces are in `balm/lanes/atrest.py` (sealed facts in a column
of their own, keyed tags as described above with one key table per lane, ordering
after opening, and the batched start-up backfill). Each lane's old plain columns
stay in the schema, empty, behind triggers that refuse a value. The full list,
column by column, with the reason for every column that stays plain, is the
allowlist `tests/lanes/atrest/atrest_classes.py`; `tests/lanes/atrest/` holds the tests that
enforce it. Trials needed no change: its catalog is public reference data and
what a member saves was already sealed.
