#!/usr/bin/env bash
# preflight.sh — acceptance probes against a BALM instance.
#
#   preflight.sh BASE_URL [--routes FILE] [--e2e] [--dry-run]
#   preflight.sh --probe-only BASE_URL [--routes FILE]   (internal: used by
#     lib/e2e.sh to run probe sections 1-6 against its live staging instance)
#
# BASE_URL https://… (production, through nginx) or http://127.0.0.1:PORT
# (staging — the TLS/redirect/rate-limit checks are skipped with a SKIP line:
# all three are nginx responsibilities, absent on loopback staging).
#
# Checks: TLS+redirect · security headers present EXACTLY once each (catches
# nginx duplicating the app's headers; the app owns them, CONTRACT §4) · every
# route in api-routes.txt answers its expected unauthenticated status (200
# unauthenticated = FINDING, reported as FAIL) · CSRF/Origin refusal · rate
# limit trips on /api/auth/ · 401 JSON envelope shape.
#
# --e2e: compatibility spelling for two REAL synthetic recovery/ASGI drills.
# The secret-printing legacy auth happy-path shell flow is retired. This option
# does NOT claim invite/TOTP/upload acceptance; parent owns those user-flow gates.
set -euo pipefail
KIT_DIR="$(cd "$(dirname "$0")" && pwd)"
# shellcheck source=lib/common.sh
. "$KIT_DIR/lib/common.sh"

BASE_URL=""; E2E=0; PROBE_ONLY=0; ROUTES_FILE="$KIT_DIR/api-routes.txt"; prev=""
for arg in "$@"; do
  if [ "$prev" = "--routes" ]; then ROUTES_FILE="$arg"; prev=""; continue; fi
  case "$arg" in
    --e2e) E2E=1 ;;
    --probe-only) PROBE_ONLY=1 ;;   # internal: never starts anything
    --dry-run) # shellcheck disable=SC2034  # consumed by lib/common.sh
      DRY_RUN=1 ;;
    --routes) prev="$arg" ;;
    -h|--help) sed -n '2,24p' "$0"; exit 0 ;;
    *) [ -z "$BASE_URL" ] && BASE_URL="$arg" || die "unexpected arg: $arg" ;;
  esac
done
if [ "$E2E" = 1 ]; then BALM_ALLOW_TEMPLATE=1; fi
load_env
DEFAULT_PY="$(p "$BALM_VENV_DIR")/bin/python"   # keep $() out of ${:-} (bash 3.2 parse)
PY="${BALM_PYTHON:-$DEFAULT_PY}"
STAGING="${BALM_STAGING_HOST:-127.0.0.1}:${BALM_STAGING_PORT:-8710}"
if [ -z "$BASE_URL" ]; then
  { [ "$E2E" = 1 ] || [ "$PROBE_ONLY" = 1 ]; } && BASE_URL="http://$STAGING" || die "usage: preflight.sh BASE_URL [--e2e]"
fi

case "$BASE_URL" in
  https://*) IS_STAGING=0 ;;
  http://127.0.0.1*|http://localhost*) IS_STAGING=1 ;;
  *) die "BASE_URL must be https://… or a loopback http:// staging URL (got $BASE_URL)" ;;
esac

PASS=0; FAIL=0; SKIP=0
pass() { printf 'PASS %s\n' "$*"; PASS=$((PASS+1)); }
failp() { printf 'FAIL %s\n' "$*"; FAIL=$((FAIL+1)); }
skipped() { printf 'SKIP %s\n' "$*"; SKIP=$((SKIP+1)); }
hdr() { printf '\n== %s ==\n' "$*"; }
ORIGIN="${BALM_PUBLIC_ORIGIN:-$BASE}"

run_probes() {
  # ---------------------------------------------------------------- 0 env template
  hdr "0. balm.env.example app vars == print-env (E9)"
  if in_dry_run; then
    printf 'DRY-RUN: %s %s/check_env_example.py --python %s\n' "$PY" "$KIT_DIR" "$KIT_DIR"
  else
    if out="$("$PY" "$KIT_DIR/check_env_example.py" --python "$PY" 2>&1)"; then
      pass "$out"
    else
      failp "env template drifted from print-env — $out"
    fi
  fi

  # ---------------------------------------------------------------- 1 TLS + redirect
  hdr "1. TLS + redirect ($([ "$IS_STAGING" = 1 ] && echo staging || echo production))"
  if in_dry_run; then
    printf 'DRY-RUN: %s (http->https redirect 301/308; https reachable; cert expiry >= 14d)\n' "$BASE_URL"
    if [ "$IS_STAGING" = 1 ]; then printf 'DRY-RUN: (staging: these would be skipped)\n'; fi
  elif [ "$IS_STAGING" = 1 ]; then
    skipped "redirect+TLS: staging is plain-http loopback by design (nginx owns these in prod)"
  else
    HTTP_URL="$(printf '%s' "$BASE_URL" | sed 's|^https://|http://|')"
    code="$(curl -s -o /dev/null -w '%{http_code}' --max-time 15 "$HTTP_URL/x" || echo 000)"
    case "$code" in 301|308) pass "http:// -> $code redirect to https";; *) failp "http:// returned $code (want 301/308 redirect)";; esac
    code="$(curl -s -o /dev/null -w '%{http_code}' --max-time 15 "$BASE_URL/" || echo 000)"
    case "$code" in 2*|3*) pass "https reachable ($code)";; *) failp "https unreachable: $code";; esac
    # cert expiry >= 14 days (works on GNU and BSD date)
    host="$(printf '%s' "$BASE_URL" | sed -E 's|^https://([^/]+).*|\1|')"
    end="$(echo | openssl s_client -servername "$host" -connect "$host:443" 2>/dev/null \
           | openssl x509 -noout -enddate 2>/dev/null | cut -d= -f2- || true)"
    if [ -n "$end" ]; then
      exp="$(date -j -f "%b %e %H:%M:%S %Y" "$end" +%s 2>/dev/null || date -d "$end" +%s 2>/dev/null || echo 0)"
      left=$(( (exp - $(date +%s)) / 86400 ))
      [ "$left" -ge 14 ] && pass "cert valid for ${left}d" || failp "cert expires in ${left}d (<14)"
    else
      failp "could not read certificate expiry for $host"
    fi
  fi

  # ---------------------------------------------------------------- 2 headers
  hdr "2. security headers (present, EXACTLY once — nginx must add none)"
  HEADERS_TMP="$(mktemp "${TMPDIR:-/tmp}/balm-headers.XXXXXX")"
  _hdr_tmp="$HEADERS_TMP"
  if in_dry_run; then
    printf 'DRY-RUN: curl -sD %s %s/login, then check 5 headers each count==1\n' "$HEADERS_TMP" "$BASE_URL"
    rm -f "$HEADERS_TMP"
  else
    curl -s -D "$HEADERS_TMP" -o /dev/null --max-time 15 "$BASE_URL/login" || true
    check_header() { # $1 header name  $2 required substring
      local n; n="$(tr -d '\r' < "$_hdr_tmp" | grep -ci "^$1:" || true)"
      if [ "$n" = "0" ]; then failp "$1: MISSING"; return; fi
      if [ "$n" != "1" ]; then failp "$1 appears $n times (duplicate — is nginx adding it too?)"; return; fi
      if tr -d '\r' < "$_hdr_tmp" | grep -i "^$1:" | grep -qF "$2"; then
        pass "$1 ok ($2)"
      else
        failp "$1 present but does not contain '$2'"
      fi
    }
    check_header content-security-policy "default-src 'self'"
    check_header strict-transport-security "max-age=63072000"
    check_header x-content-type-options "nosniff"
    check_header referrer-policy "no-referrer"
    check_header permissions-policy "camera=()"
    rm -f "$HEADERS_TMP"
  fi

  # ---------------------------------------------------------------- 3 routes
  hdr "3. every /api route answers unauthenticated (from $ROUTES_FILE)"
  local method path expected note code want okstat oldifs extra
  if [ -f "$ROUTES_FILE" ]; then
    while read -r method path expected note; do
      case "$method" in ''|'#'*) continue ;; esac
      if in_dry_run; then printf 'DRY-RUN: %s %s expect %s\n' "$method" "$path" "$expected"; continue; fi
      extra=""
      if [ "$method" != "GET" ] && [ "$method" != "HEAD" ]; then
        extra='-H Content-Type:application/json -d {}'
      fi
      # shellcheck disable=SC2086
      code="$(curl -s -o /dev/null -w '%{http_code}' --max-time 15 -X "$method" \
        -H "Origin: $ORIGIN" $extra "$BASE_URL$path" || echo 000)"
      okstat=0
      oldifs="$IFS"; IFS=','
      for want in $expected; do [ "$code" = "$want" ] && okstat=1; done
      IFS="$oldifs"
      if [ "$okstat" = 1 ]; then PASS=$((PASS+1)); printf 'PASS %s %s -> %s\n' "$method" "$path" "$code"
      elif [ "$code" = "200" ]; then
        failp "$method $path -> 200 UNAUTHENTICATED — FINDING: route answers anonymous requests"
      else failp "$method $path -> $code (want $expected) ${note:+[$note]}"; fi
    done < "$ROUTES_FILE"
  else
    failp "routes file missing: $ROUTES_FILE"
  fi

  # ---------------------------------------------------------------- 4 CSRF/Origin refusal
  hdr "4. CSRF + Origin refusal"
  if in_dry_run; then
    printf 'DRY-RUN: POST /api/auth/login bad-Origin -> expect 403; good-Origin no-CSRF -> expect 400/401/403\n'
  else
    bad_origin="$(curl -s -o /dev/null -w '%{http_code}' --max-time 15 -X POST \
      -H "Origin: https://evil-synthetic.example" -H 'Content-Type: application/json' \
      -d '{"email":"probe@synthetic.test","password":"synthetic-pass-123456"}' \
      "$BASE_URL/api/auth/login" || echo 000)"
    case "$bad_origin" in
      403) pass "cross-origin POST rejected 403 (csrf)" ;;
      401) pass "cross-origin POST rejected 401 (auth checked first)" ;;
      *)   failp "cross-origin POST returned $bad_origin (want 403/401)" ;;
    esac
    no_token="$(curl -s -o /dev/null -w '%{http_code}' --max-time 15 -X POST \
      -H "Origin: $ORIGIN" -H 'Content-Type: application/json' \
      -d '{"email":"probe@synthetic.test","password":"synthetic-pass-123456"}' \
      "$BASE_URL/api/auth/login" || echo 000)"
    case "$no_token" in
      400|401|403) pass "no-CSRF POST not accepted ($no_token)" ;;
      *)           failp "no-CSRF POST returned $no_token — NOT acceptable" ;;
    esac
    [ "$bad_origin" = "200" ] && failp "SECURITY: login answered 200 cross-origin!"
  fi

  # ---------------------------------------------------------------- 5 rate limit
  hdr "5. rate limit trips on /api/auth/ (nginx zone 5r/m burst 10)"
  if [ "$IS_STAGING" = 1 ]; then
    skipped "rate limit: no nginx in front of staging (prod-only check)"
  elif in_dry_run; then
    printf 'DRY-RUN: 15 rapid GETs %s/api/auth/session; expect >=1 429\n' "$BASE_URL"
  else
    local saw429=0 i=0 c
    while [ $i -lt 15 ]; do
      c="$(curl -s -o /dev/null -w '%{http_code}' --max-time 15 "$BASE_URL/api/auth/session" || echo 000)"
      [ "$c" = "429" ] && saw429=$((saw429+1))
      i=$((i+1))
    done
    if [ "$saw429" -ge 1 ]; then pass "429 observed after 15 rapid requests ($saw429 throttled)"
    else failp "15 rapid /api/auth/ requests, no 429 — nginx limit_req missing?"; fi
  fi

  # ---------------------------------------------------------------- 6 error envelope shape
  hdr "6. JSON error envelope shape (401 from /api/auth/session)"
  if in_dry_run; then
    printf 'DRY-RUN: GET %s/api/auth/session must be {"ok":false,"error":{"code":"auth_required",…}}\n' "$BASE_URL"
  else
    local body verdict
    body="$(curl -s --max-time 15 "$BASE_URL/api/auth/session" || true)"
    verdict="$(printf '%s' "$body" | "$PY" "$KIT_DIR/preflight_json.py" check-envelope || true)"
    case "$verdict" in
      ok) pass "401 body is the standard envelope (auth_required)" ;;
      *)  failp "401 body shape wrong (response content suppressed)" ;;
    esac
  fi
}

summary() { printf '\n== summary: PASS=%d FAIL=%d SKIP=%d ==\n' "$PASS" "$FAIL" "$SKIP"; }

if [ "$PROBE_ONLY" = 1 ]; then
  run_probes
  summary
  [ "$FAIL" = 0 ] || exit 1
  exit 0
fi

if [ "$E2E" = 1 ]; then
  if in_dry_run; then
    run_probes
    hdr "7. synthetic recovery/ASGI drill (runs TWICE)"
    printf 'DRY-RUN: canonical real backup/restore/app/mutant drill — twice; no auth-flow acceptance claim\n'
    summary
    exit 0
  fi
  # No auth-flow claim: these are in-process real ASGI/recovery drills only.
  hdr "7. synthetic recovery/ASGI drill (runs TWICE)"
  e2e_fail=0
  round=1
  while [ $round -le 2 ]; do
    printf -- '--- e2e round %d/2 ---\n' "$round"
    if ! bash "$KIT_DIR/lib/e2e.sh" "$PY" "$STAGING" "$ROUTES_FILE" "$KIT_DIR"; then e2e_fail=1; fi
    round=$((round+1))
  done
  [ "$e2e_fail" = 0 ] && pass "real synthetic recovery/ASGI drill OK both rounds (not auth-flow acceptance)" || failp "recovery/ASGI drill failed"
  summary
  [ "$FAIL" = 0 ] || exit 1
  exit 0
fi

run_probes
summary
[ "$FAIL" = 0 ] || exit 1
exit 0
