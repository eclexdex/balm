#!/usr/bin/env bash
# LEAD-CONSENT acceptance suite.   bash ~/balm-suite/spine/consent/tests/test_all.sh   (exit 0 = GREEN)
# Runs on the-runtime-host against the live service 127.0.0.1:18910 (starts it via run.sh if it is down).
# SYNTHETIC ONLY: every subject is a fresh Patient/SYN-T<utc>-<rand>-*; typed names start with "SYN".
# The ledger is append-only BY DESIGN, so the synthetic records this suite creates persist.
# Optional: RESTART_CHECK=1 also restarts the service and re-checks state (briefly interrupts siblings).
# Secrets: CONSENT_TOKEN is read from SPINE-CREDS.env into a 0600 header file (curl -H @file), never argv.
set -uo pipefail
LANE="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$LANE"
BASE="http://127.0.0.1:18910"
PY="$LANE/.venv/bin/python"
TC=("$PY" "$LANE/tests/tcheck.py")
KEYS="${SPINE_KEYS_FILE:-~/balm-suite/SPINE-CREDS.env}"
mkdir -p "$LANE/run"
TMP="$(mktemp -d "$LANE/run/test.XXXXXX")"
trap 'rm -rf "$TMP"' EXIT
umask 077
PASSES=0
CODE=""

pass() { PASSES=$((PASSES + 1)); printf 'PASS %02d  %s\n' "$PASSES" "$*"; }
fail() {
  printf 'FAIL     %s\n' "$*"
  if [[ -s "$TMP/body" ]]; then echo "--- last response body (first 600 bytes):"; head -c 600 "$TMP/body"; echo; fi
  echo "RESULT: RED ($PASSES checks passed before the failure)"; exit 1
}
req() { # METHOD PATH [curl args...] -> $CODE, $TMP/body, $TMP/hdrs
  local m="$1" p="$2"; shift 2
  CODE="$(curl -sS -o "$TMP/body" -D "$TMP/hdrs" -w '%{http_code}' -X "$m" "$BASE$p" "$@" 2>"$TMP/curl.err")" || CODE="curl_error:$(head -c 200 "$TMP/curl.err")"
}
expect() { [[ "$CODE" == "$1" ]] || fail "$2 (expected HTTP $1, got $CODE)"; }
jb() { jq -r "$1" "$TMP/body"; }
jt() { jq -e "$@" "$TMP/body" >/dev/null; }
urlenc() { jq -rn --arg v "$1" '$v|@uri'; }
gate() { req GET "/gate/intake_complete?subject_ref=$(urlenc "$1")"; expect 200 "gate query $1"; }
sizes() { local f; for f in ledger/consents.jsonl chain/chain.jsonl; do if [[ -f "$f" ]]; then stat -c %s "$f"; else echo 0; fi; done | tr '\n' ' '; }

( set +u; . "$KEYS" >/dev/null 2>&1; printf 'Authorization: Bearer %s\n' "${CONSENT_TOKEN:-}" ) > "$TMP/auth.hdr"
grep -q 'Bearer .\{16,\}' "$TMP/auth.hdr" || fail "CONSENT_TOKEN not available from $KEYS"
printf 'Authorization: Bearer %s\n' "wrong-token-000000000000000000" > "$TMP/bad.hdr"
AUTH=(-H "@$TMP/auth.hdr")
BAD=(-H "@$TMP/bad.hdr")
JSON=(-H "Content-Type: application/json")
FORM=(-H "Content-Type: application/x-www-form-urlencoded")
ALL4="interview,genome_analysis,literature,results_display"

RUN="T$(date -u +%Y%m%d%H%M%S)-$(od -An -N3 -tx1 /dev/urandom | tr -d ' \n')"
S_FULL="Patient/SYN-$RUN-full"
S_PART="Patient/SYN-$RUN-part"
S_MISS="Patient/SYN-$RUN-miss"
echo "run=$RUN  subjects: $S_FULL  $S_PART  $S_MISS"

echo "== 0. service up, bind, integrity"
bash ./run.sh start >/dev/null || fail "run.sh start"
req GET /health; expect 200 "health"
jt '.ok == true and .synthetic_only == true' || fail "custody integrity ok + synthetic_only at start"
pass "service healthy; verify-on-read integrity ok; synthetic_only=true"
binds="$(ss -ltnH 'sport = :18910' | awk '{print $4}' | sort -u | tr '\n' ' ')"
[[ "$binds" == "127.0.0.1:18910 " ]] || fail "bind must be 127.0.0.1:18910 only (got: $binds)"
pass "listener is 127.0.0.1:18910 only"

echo "== 1. auth: Bearer CONSENT_TOKEN on every POST (form path needs a bearer-minted ticket)"
before="$(sizes)"
body_full="{\"subject_ref\":\"$S_FULL\",\"allowed\":[\"interview\"],\"signer_name\":\"SYN X\",\"esign_ack\":true}"
req POST /consent "${JSON[@]}" --data "$body_full"; expect 401 "POST /consent no token"; pass "POST /consent without token -> 401"
req POST /consent "${BAD[@]}" "${JSON[@]}" --data "$body_full"; expect 401 "POST /consent wrong token"; pass "POST /consent with wrong token -> 401"
req POST /sign/link "${JSON[@]}" --data "{\"subject_ref\":\"$S_FULL\"}"; expect 401 "sign/link no token"; pass "POST /sign/link without token -> 401"
req POST /consent/CN-20261103-0000/revoke "${JSON[@]}" --data '{}'; expect 401 "revoke no token"; pass "POST /consent/{cid}/revoke without token -> 401"
req POST /consent "${FORM[@]}" --data-urlencode "subject_ref=$S_FULL" --data-urlencode "signer_name=SYN X" --data "allowed=interview&esign_ack=yes"
expect 401 "form no ticket"; pass "form POST without signing ticket -> 401"
req POST /consent "${FORM[@]}" --data-urlencode "subject_ref=$S_FULL" --data-urlencode "t=eyJmb3JnZWQiOjF9.Zm9yZ2Vk" --data-urlencode "signer_name=SYN X" --data "allowed=interview&esign_ack=yes"
expect 401 "form forged ticket"; pass "form POST with forged ticket -> 401"
req GET "/sign?subject_ref=$(urlenc "$S_FULL")"; expect 401 "sign page no ticket"; pass "GET /sign with neither ticket nor bearer -> 401 (no bearer bypass)"
req GET /health -H "Host: rebind.example"; expect 400 "foreign Host header"; pass "foreign Host header -> 400 (DNS-rebinding guard; allowed hosts 127.0.0.1/localhost)"
[[ "$(sizes)" == "$before" ]] || fail "rejected requests must append nothing"
pass "rejected requests appended nothing (ledger+chain sizes unchanged: $before)"

echo "== 2. gate state MISSING"
gate "$S_MISS"
jt 'keys == ["intake_complete","reason"] and .intake_complete == false and (.reason|test("no consent"))' || fail "missing -> false"
pass "gate MISSING -> intake_complete=false ('$(jb .reason)')"

echo "== 3. e-sign flow: signing link -> page -> form POST -> receipt + artifacts"
req POST /sign/link "${AUTH[@]}" "${JSON[@]}" --data "{\"subject_ref\":\"$S_FULL\"}"; expect 201 "sign link"
URL="$(jb .url)"; [[ "$URL" == /sign\?subject_ref=* ]] || fail "sign link url shape"
pass "POST /sign/link (bearer) -> one-time signing URL (ticket_id $(jb .ticket_id), expires $(jb .expires_ts))"
req GET "$URL"; expect 200 "sign page"
grep -qi "^content-security-policy: default-src 'none'" "$TMP/hdrs" || fail "CSP header missing"
! grep -Eiq "https?://|<script|<link|@import|src=|url\(" "$TMP/body" || fail "sign page has external refs/scripts"
grep -q 'name="viewport" content="width=device-width' "$TMP/body" || fail "viewport meta"
[[ "$(grep -o 'name="allowed"' "$TMP/body" | wc -l)" == 4 ]] || fail "4 scope checkboxes"
grep -q 'name="signer_name"' "$TMP/body" && grep -q 'name="esign_ack"' "$TMP/body" || fail "typed-name / esign fields"
grep -q "Date: <b>$(date -u +%Y-%m-%d)</b>" "$TMP/body" || fail "auto date"
pass "sign page: mobile viewport, 4 scope checkboxes, typed name, auto date, e-sign ack; CSP default-src 'none'; zero external refs/scripts"
TICKET="$("${TC[@]}" hidden t < "$TMP/body")" || fail "ticket hidden field"
req POST /consent "${FORM[@]}" --data-urlencode "subject_ref=$S_FULL" --data-urlencode "t=$TICKET" \
  --data-urlencode "signer_name=SYN Tester Alpha" --data "allowed=interview&allowed=genome_analysis&allowed=literature&allowed=results_display&esign_ack=yes"
expect 201 "form sign"
grep -q "Consent recorded" "$TMP/body" || fail "receipt page"
CID_FULL="$(grep -o 'CN-[0-9]\{8\}-[0-9a-f]\{4\}' "$TMP/body" | head -1)"
[[ -n "$CID_FULL" ]] || fail "consent id on receipt"
cp "$TMP/body" "$TMP/receipt_full.html"
pass "form POST with ticket -> 201 receipt page for $CID_FULL"
req POST /consent "${FORM[@]}" --data-urlencode "subject_ref=$S_FULL" --data-urlencode "t=$TICKET" \
  --data-urlencode "signer_name=SYN Tester Alpha" --data "allowed=interview&esign_ack=yes"
expect 409 "ticket replay"; grep -q "$CID_FULL" "$TMP/body" || fail "replay page names the consent on file"
pass "replayed signing ticket -> 409 (single-use; names $CID_FULL)"
req GET "$URL"; expect 409 "used link page"; pass "re-opening a used signing link -> 409"

echo "== 4. API path: PARTIAL consent (no genome_analysis)"
req POST /consent "${AUTH[@]}" "${JSON[@]}" --data "{\"subject_ref\":\"$S_PART\",\"allowed\":[\"literature\",\"interview\"],\"signer_name\":\"SYN Tester Beta\",\"esign_ack\":true}"
expect 201 "api partial"
CID_PART="$(jb .consent_id)"; HASH_PART="$(jb .hash)"
jt '.record.allowed == ["interview","literature"] and .record.status == "active" and .superseded == []' || fail "partial record"
pass "API POST /consent (bearer) -> 201 $CID_PART; allowed canonicalized to enum order"

echo "== 5. record == contract schema; hash recomputes independently"
req GET "/consent/$CID_FULL"; expect 200 "get full"
"${TC[@]}" record --status active --subject "$S_FULL" --allowed "$ALL4" --prev zeros --lane "$LANE" < "$TMP/body" >/dev/null || fail "full record contract check"
HASH_FULL="$(jb .hash)"
grep -q "$HASH_FULL" "$TMP/receipt_full.html" || fail "receipt shows record hash"
pass "GET /consent/$CID_FULL: exact contract keys+order, CN- id, method esign, prev=64 zeros, hash recomputes"
req GET "/consent/$CID_PART"; expect 200 "get part"
"${TC[@]}" record --status active --subject "$S_PART" --allowed interview,literature --prev zeros --lane "$LANE" < "$TMP/body" >/dev/null || fail "partial record contract check"
pass "GET /consent/$CID_PART: contract record ok"
req GET "/consent?subject_ref=$(urlenc "$S_FULL")"; expect 200 "list"
jt --arg c "$CID_FULL" 'length == 1 and .[0].consent_id == $c' || fail "list by subject"
pass "GET /consent?subject_ref=... -> [$CID_FULL]"

echo "== 6. gate states PARTIAL and ACTIVE"
gate "$S_PART"
jt '.intake_complete == false and (.reason|test("does not allow genome_analysis"))' || fail "partial -> false"
pass "gate PARTIAL -> false ('$(jb .reason)')"
gate "$S_FULL"
jt '.intake_complete == true and (.reason|test("allows genome_analysis"))' || fail "active -> true"
pass "gate ACTIVE -> true ('$(jb .reason)')"

echo "== 7. artifact copy per signed consent"
for cid in "$CID_FULL" "$CID_PART"; do
  [[ -s "artifacts/$cid.html" && -s "artifacts/$cid.pdf" ]] || fail "artifacts for $cid"
  [[ "$(head -c 5 "artifacts/$cid.pdf")" == "%PDF-" ]] || fail "pdf header $cid"
  pdftotext "artifacts/$cid.pdf" - 2>/dev/null | grep -q "$cid" || fail "pdftotext cannot read $cid"
  grep -q "$cid" "artifacts/$cid.html" || fail "html artifact content $cid"
done
cmp -s "$TMP/receipt_full.html" "artifacts/$CID_FULL.html" || fail "stored HTML artifact != receipt the signer saw"
pass "HTML+PDF artifact per consent; PDFs parse (pdftotext finds the id); stored HTML == receipt shown to signer (byte-identical)"

echo "== 8. chain verify (pre-revoke)"
[[ "$("$PY" tools/verify.py --chain-only 2>/dev/null | tail -1)" == "True" ]] || fail "chain verify"
pass "chain verify True (adapted l4-swarm verifier, contract genesis = 64 zeros)"
"$PY" tools/verify.py > "$TMP/verify.out" 2>&1; [[ "$(tail -1 "$TMP/verify.out")" == "True" ]] || { cat "$TMP/verify.out"; fail "full custody audit"; }
pass "full custody audit True: $(head -1 "$TMP/verify.out" | jq -c '{chain_events,ledger_lines,consents,artifacts_checked}')"

echo "== 9. revoke = append-only (byte-prefix invariant)"
cp ledger/consents.jsonl "$TMP/ledger.before"; cp chain/chain.jsonl "$TMP/chain.before"
ino_before="$(stat -c %i ledger/consents.jsonl chain/chain.jsonl | tr '\n' ' ')"
req POST "/consent/$CID_FULL/revoke" "${AUTH[@]}" "${JSON[@]}" --data '{"reason":"subject_request"}'; expect 200 "revoke"
jt --arg h "$HASH_FULL" '.record.status == "revoked" and .record.prev == $h and .revoked_version_hash == $h and .hash != $h' || fail "revocation version"
pass "revoke (bearer) -> new version: status revoked, prev = hash of the active version"
for pair in "ledger.before:ledger/consents.jsonl" "chain.before:chain/chain.jsonl"; do
  old="$TMP/${pair%%:*}"; new="${pair#*:}"
  n="$(stat -c %s "$old")"; m="$(stat -c %s "$new")"
  (( m > n )) || fail "$new did not grow on revoke"
  cmp -s -n "$n" "$old" "$new" || fail "$new: first $n bytes changed (edit, not append)"
done
[[ "$(stat -c %i ledger/consents.jsonl chain/chain.jsonl | tr '\n' ' ')" == "$ino_before" ]] || fail "inode changed (file replaced)"
pass "append-only: ledger+chain old bytes are an exact prefix after revoke (cmp -n), files grew, same inodes"

echo "== 10. history preserved; gate flips true -> false"
req GET "/consent/$CID_FULL/history"; expect 200 "history"
jt --arg h "$HASH_FULL" '(.versions|length) == 2 and .versions[0].record.status == "active" and .versions[0].record.hash == $h
   and .versions[0].record.prev == ("0"*64) and .versions[1].record.status == "revoked" and .versions[1].record.prev == $h
   and .versions[1].reason == "subject_request" and .versions[0].recorded_ts != null and .versions[1].recorded_ts != null' || fail "history"
pass "history: v1 active (original hash, prev zeros) + v2 revoked (prev -> v1) both retrievable"
req GET "/consent/$CID_FULL"; expect 200 "get revoked"
"${TC[@]}" record --status revoked --subject "$S_FULL" --allowed "$ALL4" --prev "$HASH_FULL" --lane "$LANE" < "$TMP/body" >/dev/null || fail "revoked record contract check"
pass "GET /consent/$CID_FULL -> revoked version, contract schema, hash recomputes"
gate "$S_FULL"
jt '.intake_complete == false and (.reason|test("revoked"))' || fail "gate after revoke"
pass "gate ACTIVE -> REVOKED flips true -> false ('$(jb .reason)')"
before="$(sizes)"
req POST "/consent/$CID_FULL/revoke" "${AUTH[@]}" "${JSON[@]}" --data '{}'; expect 409 "double revoke"
[[ "$(sizes)" == "$before" ]] || fail "double revoke appended"
pass "second revoke -> 409, nothing appended"

echo "== 11. newest signature is operative (supersede, append-only)"
req POST /consent "${AUTH[@]}" "${JSON[@]}" --data "{\"subject_ref\":\"$S_PART\",\"allowed\":[\"interview\",\"genome_analysis\"],\"signer_name\":\"SYN Tester Beta\",\"esign_ack\":true}"
expect 201 "re-sign"
CID_PART2="$(jb .consent_id)"
jt --arg c "$CID_PART" '.superseded == [$c]' || fail "supersede list"
gate "$S_PART"; jt --arg c "$CID_PART2" '.intake_complete == true and (.reason|contains($c))' || fail "gate after re-sign"
req GET "/consent/$CID_PART/history"; expect 200 "history part"
jt --arg c "$CID_PART2" --arg h "$HASH_PART" '(.versions|length) == 2 and .versions[1].record.status == "revoked" and .versions[1].record.prev == $h
   and .versions[1].reason == "superseded" and .versions[1].superseded_by == $c' || fail "superseded history"
pass "re-sign $CID_PART2 supersedes $CID_PART (revoked v2, reason superseded); gate PARTIAL -> ACTIVE true"

echo "== 12. synthetic-only + validation rails (nothing appended on rejection)"
before="$(sizes)"
bad() { req POST /consent "${AUTH[@]}" "${JSON[@]}" --data "$1"; expect "$2" "$3"; jt ".error == \"$4\"" || fail "$3: error code"; }
bad "{\"subject_ref\":\"$S_MISS\",\"allowed\":[\"interview\"],\"signer_name\":\"Jane Doe\",\"esign_ack\":true}" 422 "real-looking name" synthetic_only
bad '{"subject_ref":"Patient/12345","allowed":["interview"],"signer_name":"SYN X","esign_ack":true}' 422 "non-SYN id" synthetic_only
bad "{\"subject_ref\":\"$S_MISS\",\"allowed\":[\"telepathy\"],\"signer_name\":\"SYN X\",\"esign_ack\":true}" 422 "unknown scope" invalid_allowed
bad "{\"subject_ref\":\"$S_MISS\",\"allowed\":[],\"signer_name\":\"SYN X\",\"esign_ack\":true}" 422 "empty allow" nothing_allowed
bad "{\"subject_ref\":\"$S_MISS\",\"allowed\":[\"interview\"],\"signer_name\":\"SYN X\",\"esign_ack\":false}" 422 "no esign ack" esign_ack_required
bad "{\"subject_ref\":\"$S_MISS\",\"allowed\":[\"interview\"],\"signer_name\":\"SYN X\",\"esign_ack\":true,\"status\":\"active\"}" 422 "unknown field" unknown_fields
bad "{\"subject_ref\":\"$S_MISS\",\"scope\":[\"interview\"],\"allowed\":[\"genome_analysis\"],\"signer_name\":\"SYN X\",\"esign_ack\":true}" 422 "allowed outside scope" invalid_allowed
[[ "$(sizes)" == "$before" ]] || fail "validation rejections appended"
pass "422 on: real-looking typed name, non-SYN/non-UUID subject, unknown scope, empty allow, no e-sign ack, unknown field, allowed outside scope; nothing appended"
req GET "/gate/intake_complete"; expect 422 "gate no subject"; jt '.intake_complete == false' || fail "gate 422 body"
req GET "/consent"; expect 422 "bulk list"
req GET "/consent/CN-19990101-ffff"; expect 404 "unknown cid"
req POST "/consent/CN-19990101-ffff/revoke" "${AUTH[@]}" "${JSON[@]}" --data '{}'; expect 404 "revoke unknown"
pass "gate without subject -> 422 {intake_complete:false}; bulk listing refused (422); unknown cid -> 404 (GET + revoke)"
EXPIRED="$("${TC[@]}" mint --hdr "$TMP/auth.hdr" --subject "$S_MISS" --ttl -60)" || fail "mint expired"
req GET "/sign?subject_ref=$(urlenc "$S_MISS")&t=$(urlenc "$EXPIRED")"; expect 401 "expired ticket"
grep -q "expired" "$TMP/body" || fail "expired message"
OTHER="$("${TC[@]}" mint --hdr "$TMP/auth.hdr" --subject "$S_MISS" --ttl 600)" || fail "mint other"
req GET "/sign?subject_ref=$(urlenc "$S_PART")&t=$(urlenc "$OTHER")"; expect 401 "ticket bound to other subject"
before="$(sizes)"
req POST /consent "${FORM[@]}" --data-urlencode "subject_ref=$S_PART" --data-urlencode "t=$OTHER" \
  --data-urlencode "signer_name=SYN Tester Beta" --data "allowed=interview&allowed=genome_analysis&esign_ack=yes"
expect 401 "form POST with hidden subject_ref swapped"
[[ "$(sizes)" == "$before" ]] || fail "swapped-subject form appended"
pass "expired signing ticket -> 401; ticket bound to another subject -> 401 on GET /sign AND on the form POST (hidden-field swap)"
gate "$S_MISS"; jt '.intake_complete == false' || fail "miss still false"
pass "gate MISSING still false after all rejected attempts"
S_UUID="Patient/$("$PY" -c 'import uuid; print(uuid.uuid4())')"
req POST /consent "${AUTH[@]}" "${JSON[@]}" --data "{\"subject_ref\":\"$S_UUID\",\"allowed\":[\"interview\",\"genome_analysis\"],\"signer_name\":\"SYN Door Handoff\",\"esign_ack\":true}"
expect 201 "uuid subject"; gate "$S_UUID"; jt '.intake_complete == true' || fail "uuid gate"
pass "Medplum-style UUID subject ($S_UUID, as LEAD-DOOR will create) accepted in synthetic-only mode; gate true"

echo "== 13. concurrency: 6 parallel API signs, custody stays consistent"
for i in 1 2 3 4 5 6; do
  curl -sS -o "$TMP/par.$i" -w '%{http_code}\n' -X POST "$BASE/consent" "${AUTH[@]}" "${JSON[@]}" \
    --data "{\"subject_ref\":\"Patient/SYN-$RUN-par$i\",\"allowed\":[\"interview\",\"genome_analysis\"],\"signer_name\":\"SYN Parallel $i\",\"esign_ack\":true}" > "$TMP/par.$i.code" &
done
wait
for i in 1 2 3 4 5 6; do [[ "$(cat "$TMP/par.$i.code")" == 201 ]] || fail "parallel sign $i"; done
[[ "$(cat "$TMP"/par.[1-6] | jq -r .consent_id | sort -u | wc -l)" == 6 ]] || fail "parallel ids unique"
"$PY" tools/verify.py > "$TMP/verify.out" 2>&1; [[ "$(tail -1 "$TMP/verify.out")" == "True" ]] || { cat "$TMP/verify.out"; fail "audit after parallel"; }
pass "6 concurrent signs -> 6x 201, 6 unique ids, full custody audit still True (flock-serialized appends)"

echo "== 14. tamper detection on COPIES (live files untouched)"
mkdir -p "$TMP/t"
cp chain/chain.jsonl "$TMP/t/chain.jsonl"; cp ledger/consents.jsonl "$TMP/t/ledger.jsonl"
"$PY" - "$TMP/t" <<'PYEOF' || fail "tamper fixture"
import json, sys, pathlib
d = pathlib.Path(sys.argv[1])
c = d / "chain.jsonl"; lines = c.read_text().splitlines(True)
r = json.loads(lines[0]); r["payload"]["tampered"] = True; lines[0] = json.dumps(r) + "\n"
(d / "chain_edit.jsonl").write_text("".join(lines))
l = (d / "ledger.jsonl").read_text().splitlines(True)
(d / "ledger_del.jsonl").write_text("".join(l[:1] + l[2:]))                       # delete a line
r = json.loads(l[-1]); r["allowed"] = ["results_display"] if r["allowed"] != ["results_display"] else ["interview"]
(d / "ledger_edit.jsonl").write_text("".join(l[:-1] + [json.dumps(r) + "\n"]))  # edit allows, keep hash
PYEOF
[[ "$("$PY" tools/verify.py --chain-only --chain "$TMP/t/chain.jsonl" 2>/dev/null | tail -1)" == "True" ]] || fail "copy verifies"
[[ "$("$PY" tools/verify.py --chain-only --chain "$TMP/t/chain_edit.jsonl" 2>/dev/null | tail -1)" == "False" ]] || fail "chain edit undetected"
[[ "$("$PY" tools/verify.py --no-artifacts --chain "$TMP/t/chain.jsonl" --ledger "$TMP/t/ledger_del.jsonl" | tail -1)" == "False" ]] || fail "ledger delete undetected"
[[ "$("$PY" tools/verify.py --no-artifacts --chain "$TMP/t/chain.jsonl" --ledger "$TMP/t/ledger_edit.jsonl" | tail -1)" == "False" ]] || fail "ledger edit undetected"
pass "verifier is not vacuous: chain payload edit, ledger line deletion, ledger allow edit -> all False"

echo "== 14b. fail-closed on integrity fault (in-process Store on a throwaway lane under run/, no port)"
"$PY" - "$TMP/fc" <<'PYEOF' > "$TMP/fc.out" 2>&1 || { cat "$TMP/fc.out"; fail "fail-closed probe"; }
import sys, pathlib
sys.dont_write_bytecode = True
lane = pathlib.Path(sys.argv[1]); sys.path.insert(0, str(pathlib.Path.cwd()))
from app.store import Store, CustodyError
from app.pdfmini import render_pdf
st = Store(lane, synthetic_only=True)
render = lambda rec, signer, sup: (b"<!doctype html><p>probe</p>", render_pdf(["probe " + rec["consent_id"]]))
r = st.create(subject_ref="Patient/SYN-FAILCLOSED-1", allowed=["genome_analysis"], signer_name="SYN Probe",
              esign_ack=True, channel="api", render=render)
assert st.gate("Patient/SYN-FAILCLOSED-1")[0] is True, "gate should be true before tamper"
led = lane / "ledger" / "consents.jsonl"
led.write_text(led.read_text().replace('"genome_analysis"', '"interview"', 1))   # tamper (throwaway lane only)
ok, reason = st.gate("Patient/SYN-FAILCLOSED-1")
assert ok is False and "integrity fault" in reason, (ok, reason)
try:
    st.create(subject_ref="Patient/SYN-FAILCLOSED-2", allowed=["interview"], signer_name="SYN Probe",
              esign_ack=True, channel="api", render=render)
    raise SystemExit("create should have been refused")
except CustodyError as e:
    assert e.status == 503 and e.code == "integrity_fault", (e.status, e.code)
print("fail-closed-ok", reason[:90])
PYEOF
pass "integrity fault fails CLOSED: gate true -> false ('$(cut -c16- "$TMP/fc.out" | head -1)...'), writes refused 503"

if [[ "${RESTART_CHECK:-0}" == "1" ]]; then
  echo "== 15. restart persistence (RESTART_CHECK=1)"
  bash ./run.sh restart >/dev/null || fail "restart"
  gate "$S_FULL"; jt '.intake_complete == false' || fail "revoked persists"
  gate "$S_PART"; jt '.intake_complete == true' || fail "active persists"
  pass "after run.sh restart: revoked stays false, active stays true (state is the on-disk ledger)"
else
  echo "== 15. restart persistence: SKIPPED (set RESTART_CHECK=1)"
fi

echo "== 16. final custody audit"
"$PY" tools/verify.py > "$TMP/verify.out" 2>&1; [[ "$(tail -1 "$TMP/verify.out")" == "True" ]] || { cat "$TMP/verify.out"; fail "final audit"; }
[[ "$("$PY" tools/verify.py --chain-only 2>/dev/null | tail -1)" == "True" ]] || fail "final chain verify"
pass "final: chain verify True; custody audit True $(head -1 "$TMP/verify.out" | jq -c '{chain_events,ledger_lines,consents,active,artifacts_checked}')"

echo "== 17. ANKLE-GATE: real-subject mode (subject_mode=real; synthetic lane byte-unchanged)"
# Fixture UUID-shaped subjects only - no real person. The grammar a real door registration
# produces per ERRATA-2 §2 (Patient/<Medplum UUID>).
HSUF="$(od -An -N4 -tx1 /dev/urandom | tr -d ' \n')"
R1="Patient/${SUF8:-$HSUF}-a11b-4c2d-8e3f-444455556666"
HSUF2="$(od -An -N4 -tx1 /dev/urandom | tr -d ' \n')"
R2="Patient/${HSUF2}-b22c-4d3e-8f40-444455557777"
HSUF3="$(od -An -N4 -tx1 /dev/urandom | tr -d ' \n')"
R3="Patient/${HSUF3}-c33d-4e4f-8050-444455558888"
echo "real-mode fixtures: $R1 $R2 $R3"
before17="$(sizes)"

req GET "/gate/intake_complete?subject_ref=$(urlenc "$R1")&subject_mode=banana"; expect 422 "gate invalid subject_mode"
pass "gate rejects invalid subject_mode (banana -> 422)"
req POST /sign/link "${AUTH[@]}" "${JSON[@]}" --data "{\"subject_ref\":\"$R1\",\"subject_mode\":\"banana\"}"; expect 422 "sign/link invalid subject_mode"
pass "/sign/link rejects invalid subject_mode (banana -> 422)"
[[ "$(sizes)" == "$before17" ]] || fail "rejected real-mode requests appended nothing"

req POST /consent "${AUTH[@]}" "${JSON[@]}" --data "{\"subject_ref\":\"$R1\",\"allowed\":[\"genome_analysis\"],\"signer_name\":\"Real Person\",\"esign_ack\":true}"; expect 422 "synthetic lane still requires SYN signer"
pass "absent subject_mode = synthetic: non-SYN signer still refused 422 (synthetic lane unchanged)"
req POST /consent "${AUTH[@]}" "${JSON[@]}" --data "{\"subject_ref\":\"$R1\",\"subject_mode\":\"synthetic\",\"allowed\":[\"genome_analysis\"],\"scope\":[\"interview\",\"genome_analysis\",\"literature\",\"results_display\",\"real_self\"],\"signer_name\":\"SYN X\",\"esign_ack\":true}"; expect 422 "real_self misuse"
pass "synthetic registration cannot be offered/allowed real_self (422 real_scope_misuse)"

req POST /consent "${AUTH[@]}" "${JSON[@]}" --data "{\"subject_ref\":\"$R1\",\"subject_mode\":\"real\",\"allowed\":[\"real_self\",\"genome_analysis\",\"literature\",\"results_display\"],\"signer_name\":\"Real Fixture One\",\"esign_ack\":true}"; expect 201 "real full consent"
CID1="$(jb '.consent_id')"
jb '.record' > "$TMP/rec17"
"$PY" tests/tcheck.py record --status active --subject "$R1" --allowed real_self,genome_analysis,literature,results_display --prev zeros --mode real --lane "$LANE" < "$TMP/rec17" >/dev/null || fail "tcheck real record"
pass "real-mode consent 201 (non-SYN signer accepted for subject_mode=real); record contract-valid (scope=5-scope enum)"

req GET "/gate/intake_complete?subject_ref=$(urlenc "$R1")&subject_mode=real"; expect 200 "gate real ok"
jt '.intake_complete == true' || fail "gate real true"
jt '.reason | contains("real-subject")' || fail "gate real reason"
pass "gate subject_mode=real -> true (real_self + all analysis scopes allowed)"

req POST /consent "${AUTH[@]}" "${JSON[@]}" --data "{\"subject_ref\":\"$R2\",\"subject_mode\":\"real\",\"allowed\":[\"genome_analysis\",\"literature\",\"results_display\"],\"signer_name\":\"Real Fixture Two\",\"esign_ack\":true}"; expect 201 "real consent without real_self"
req GET "/gate/intake_complete?subject_ref=$(urlenc "$R2")&subject_mode=real"; expect 200 "gate real missing"
jt '.intake_complete == false' || fail "gate real should be false without real_self"
jt '.reason | contains("real_self")' || fail "gate reason names real_self"
pass "real consent WITHOUT real_self -> gate real false (reason names real_self)"
req GET "/gate/intake_complete?subject_ref=$(urlenc "$R2")"; expect 200 "gate default"
jt '.intake_complete == true' || fail "gate default should stay true (genome allowed)"
pass "same subject, no subject_mode param -> synthetic predicate unchanged (true on genome_analysis alone): mode-aware, not forked"

req POST /sign/link "${AUTH[@]}" "${JSON[@]}" --data "{\"subject_ref\":\"$R3\",\"subject_mode\":\"real\"}"; expect 201 "sign/link real"
LINK="$(jb '.url')"
[[ "$LINK" == *"m=real"* ]] || fail "real sign link carries m=real"
TICKET="$(printf '%s' "$LINK" | sed -n 's/.*[?&]t=\([^&]*\).*/\1/p')"
pass "/sign/link subject_mode=real -> 201, url carries m=real"
req GET "$LINK"; expect 200 "sign page real"
grep -q 'value="real_self"' "$TMP/body" || fail "real sign form offers real_self"
grep -q "REAL-SUBJECT CONSENT" "$TMP/body" || fail "real banner present"
grep -q "SYNTHETIC TEST ENVIRONMENT" "$TMP/body" && fail "real form must not show the synthetic banner"
MODEV="$("$PY" tests/tcheck.py hidden subject_mode < "$TMP/body")"
[[ "$MODEV" == "real" ]] || fail "hidden subject_mode field"
pass "GET /sign m=real renders the real-subject form (real_self offered, real banner, no SYN pattern)"

req POST /consent "${FORM[@]}" --data-urlencode "subject_ref=$R3" --data-urlencode "t=$TICKET" \
  --data-urlencode "subject_mode=real" --data-urlencode "signer_name=Real Fixture Three" \
  --data "allowed=real_self&allowed=genome_analysis&allowed=literature&allowed=results_display&esign_ack=yes"
expect 201 "real form sign"
req GET "/consent?subject_ref=$(urlenc "$R3")"; expect 200 "records R3"
jt '.[-1].allowed | contains(["real_self"])' || fail "form-signed record carries real_self"
req GET "/gate/intake_complete?subject_ref=$(urlenc "$R3")&subject_mode=real"; expect 200 "gate R3"
jt '.intake_complete == true' || fail "gate R3 real true"
pass "real-subject e-sign form flow: ticket + m=real -> 201 receipt, record allows real_self, gate real true"

echo "RESULT: GREEN ($PASSES checks)"
exit 0
