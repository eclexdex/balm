"""HTML (vanilla, inline CSS, no JS, no external refs) + PDF rendering for the e-sign flow."""
from __future__ import annotations

import html
from urllib.parse import quote

from . import pdfmini
from .disclosure import (DISCLOSURE_SHA256, DISCLOSURE_VERSION, ESIGN, INTRO, REAL_BANNER,
                         SCOPE_TEXT, SYNTH_BANNER, TITLE, WITHDRAW)
from .store import SCOPES, SYNTHETIC_SCOPES

CSP = ("default-src 'none'; style-src 'unsafe-inline'; form-action 'self'; base-uri 'none'; "
       "frame-ancestors 'none'; img-src 'none'")

CSS = """
:root{--fg:#1b1f23;--muted:#57606a;--line:#d0d7de;--accent:#0b5d3b;--warn:#6b4100;--warnbg:#fff4d6;--bad:#8a1c1c}
*{box-sizing:border-box}
html{-webkit-text-size-adjust:100%}
body{margin:0;font:16px/1.5 system-ui,-apple-system,"Segoe UI",Roboto,Helvetica,Arial,sans-serif;color:var(--fg);background:#f6f8fa}
main{max-width:640px;margin:0 auto;padding:16px}
.banner{background:var(--warnbg);color:var(--warn);border:1px solid #e6c46a;border-radius:8px;padding:10px 12px;font-weight:600;margin:0 0 12px}
h1{font-size:1.35rem;line-height:1.3;margin:12px 0 8px}
h2{font-size:1.1rem;margin:20px 0 8px}
p{margin:8px 0}
code{font-family:ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;font-size:.9em;word-break:break-all}
fieldset{border:1px solid var(--line);border-radius:8px;padding:6px 12px 10px;margin:16px 0;background:#fff;min-width:0}
legend{font-weight:600;padding:0 4px}
label.opt{display:flex;gap:12px;align-items:flex-start;padding:12px 0;border-top:1px solid var(--line);cursor:pointer}
label.opt:first-of-type{border-top:0}
input[type=checkbox]{width:24px;height:24px;flex:0 0 24px;margin:2px 0 0}
label.txt{display:block;font-weight:600;margin:8px 0 6px}
input[type=text]{width:100%;font-size:1.05rem;padding:12px;border:1px solid var(--line);border-radius:8px;background:#fff}
button{display:block;width:100%;font-size:1.1rem;padding:15px;border:0;border-radius:10px;background:var(--accent);color:#fff;font-weight:600;margin:18px 0 8px}
.muted{color:var(--muted);font-size:.92rem}
.box{background:#fff;border:1px solid var(--line);border-radius:8px;padding:12px;margin:12px 0}
.err{border-color:#e5a0a0;color:var(--bad)}
dl{margin:0;display:grid;grid-template-columns:minmax(0,max-content) minmax(0,1fr);gap:6px 12px}
dt{font-weight:600}
dd{margin:0;word-break:break-all}
ul{padding-left:20px;margin:6px 0}
a{color:var(--accent)}
""".strip()


def e(s) -> str:
    return html.escape(str(s), quote=True)


def page(title: str, body: str) -> str:
    return ("<!doctype html>\n<html lang=\"en\"><head><meta charset=\"utf-8\">"
            "<meta name=\"viewport\" content=\"width=device-width,initial-scale=1\">"
            "<meta name=\"referrer\" content=\"no-referrer\">"
            f"<title>{e(title)}</title><style>{CSS}</style></head>"
            f"<body><main>{body}</main></body></html>\n")


def sign_form(subject_ref: str, ticket: str, today: str, synthetic_only: bool,
              subject_mode: str = "synthetic") -> str:
    # ANKLE-GATE round 4: a real-subject signing page shows the real-mode banner, offers the
    # real_self scope, and drops the SYN-name pattern. Synthetic pages are byte-identical to v0.1.
    real = subject_mode == "real"
    banner = f'<p class="banner">{e(SYNTH_BANNER)}</p>' if synthetic_only and not real else ""
    if real:
        banner = f'<p class="banner">{e(REAL_BANNER)}</p>'
    opts = []
    for s in (SCOPES if real else SYNTHETIC_SCOPES):
        name, text = SCOPE_TEXT[s]
        opts.append(f'<label class="opt"><input type="checkbox" name="allowed" value="{e(s)}">'
                    f'<span><b>{e(name)}</b><br>{e(text)}</span></label>')
    pattern = ' pattern="SYN.*" title="Synthetic test names must start with SYN"' if synthetic_only and not real else ""
    body = (
        f"{banner}<h1>{e(TITLE)}</h1>"
        f'<p class="muted">For: <code>{e(subject_ref)}</code></p>'
        f"<p>{e(INTRO)}</p>"
        '<form method="post" action="/consent" autocomplete="off">'
        f'<input type="hidden" name="subject_ref" value="{e(subject_ref)}">'
        f'<input type="hidden" name="t" value="{e(ticket)}">'
        f'<input type="hidden" name="subject_mode" value="{e(subject_mode)}">'
        f'<fieldset><legend>Check each part you allow</legend>{"".join(opts)}</fieldset>'
        "<fieldset><legend>Signature</legend>"
        '<label class="txt" for="signer_name">Type your full name</label>'
        f'<input id="signer_name" name="signer_name" type="text" required minlength="2" maxlength="80"{pattern}'
        ' autocapitalize="words" spellcheck="false">'
        f'<p>Date: <b>{e(today)}</b> <span class="muted">(filled in automatically, UTC)</span></p>'
        f'<label class="opt"><input type="checkbox" name="esign_ack" value="yes" required>'
        f"<span>{e(ESIGN)}</span></label></fieldset>"
        f'<p class="muted">{e(WITHDRAW)}</p>'
        '<button type="submit">Sign consent</button>'
        f'<p class="muted">Disclosure version {e(DISCLOSURE_VERSION)}</p>'
        "</form>")
    return page(f"{TITLE} - sign", body)


def _scope_names(scopes) -> str:
    return ", ".join(SCOPE_TEXT[s][0] for s in scopes) or "none"


def receipt_html(rec: dict, signer: str, synthetic_only: bool, superseded: list) -> str:
    # ANKLE-GATE: a record that carries real_self in its offered scope was signed in real-subject
    # mode; its receipt must not claim to be synthetic.
    real = "real_self" in rec["scope"]
    banner = ""
    if real:
        banner = f'<p class="banner">{e(REAL_BANNER)}</p>'
    elif synthetic_only:
        banner = f'<p class="banner">{e(SYNTH_BANNER)}</p>'
    not_allowed = [s for s in rec["scope"] if s not in rec["allowed"]]
    sup = ""
    if superseded:
        sup = (f'<p class="box">This consent replaces your earlier consent '
               f'{e(", ".join(superseded))}, which is now withdrawn (kept on record).</p>')
    rows = [("Consent ID", f"<code>{e(rec['consent_id'])}</code>"),
            ("For", f"<code>{e(rec['subject_ref'])}</code>"),
            ("Signed by", f"{e(signer)} <span class=\"muted\">(typed signature)</span>"),
            ("Signed at", f"{e(rec['signed_ts'])}"),
            ("You allowed", e(_scope_names(rec["allowed"]))),
            ("You did not allow", e(_scope_names(not_allowed))),
            ("Status", e(rec["status"])),
            ("Method", "electronic signature (typed name + agreement to sign electronically)"),
            ("Record hash", f"<code>{e(rec['hash'])}</code>"),
            ("Previous hash", f"<code>{e(rec['prev'])}</code>"),
            ("Disclosure", f"{e(DISCLOSURE_VERSION)} <code>{e(DISCLOSURE_SHA256)}</code>")]
    dl = "".join(f"<dt>{k}</dt><dd>{v}</dd>" for k, v in rows)
    agreed = "".join(f"<li>{'[x]' if s in rec['allowed'] else '[ ]'} <b>{e(SCOPE_TEXT[s][0])}</b>: "
                     f"{e(SCOPE_TEXT[s][1])}</li>" for s in rec["scope"])
    body = (f"{banner}<h1>Consent recorded</h1>{sup}"
            f'<div class="box"><dl>{dl}</dl></div>'
            f"<h2>What you agreed to</h2><ul>{agreed}</ul>"
            f'<p class="muted">{e(WITHDRAW)}</p>'
            f'<p class="muted">A copy of this receipt is kept by the consent service as '
            f"{e(rec['consent_id'])}.html and {e(rec['consent_id'])}.pdf, and the signing is "
            "recorded in an append-only, hash-chained audit log.</p>")
    return page(f"Consent recorded - {rec['consent_id']}", body)


def receipt_pdf(rec: dict, signer: str, superseded: list) -> bytes:
    not_allowed = [s for s in rec["scope"] if s not in rec["allowed"]]
    banner = REAL_BANNER if "real_self" in rec["scope"] else SYNTH_BANNER
    lines = ["BALM CONSENT RECEIPT",
             banner,
             "",
             f"consent_id    : {rec['consent_id']}",
             f"subject_ref   : {rec['subject_ref']}",
             f"signed by     : {signer}  (typed signature)",
             f"signed_ts     : {rec['signed_ts']}",
             f"method        : {rec['method']} (typed name + agreement to sign electronically)",
             f"status        : {rec['status']}",
             f"scope offered : {', '.join(rec['scope'])}",
             f"allowed       : {', '.join(rec['allowed'])}",
             f"not allowed   : {', '.join(not_allowed) or 'none'}",
             f"record hash   : {rec['hash']}",
             f"record prev   : {rec['prev']}",
             f"disclosure    : {DISCLOSURE_VERSION}",
             f"disclosure sha: {DISCLOSURE_SHA256}"]
    if superseded:
        lines.append(f"supersedes    : {', '.join(superseded)} (withdrawn, kept on record)")
    lines += ["", "WHAT WAS AGREED"]
    for s in rec["scope"]:
        lines.append(f"[{'x' if s in rec['allowed'] else ' '}] {SCOPE_TEXT[s][0]}: {SCOPE_TEXT[s][1]}")
    lines += ["", f"E-signature: {ESIGN}", "", f"Withdrawal: {WITHDRAW}", "",
              "Custody: append-only ledger + EzraChain (spine-consent chain/chain.jsonl), 127.0.0.1:18910"]
    return pdfmini.render_pdf(lines, title=f"BALM consent receipt {rec['consent_id']}")


def error_page(status: int, title: str, message: str, back_url: str | None = None) -> str:
    back = f'<p><a href="{e(back_url)}">Go back to the form</a></p>' if back_url else ""
    body = (f'<h1>{e(title)}</h1><p class="box err">{e(message)}</p>{back}'
            f'<p class="muted">HTTP {status}</p>')
    return page(title, body)


def sign_url(subject_ref: str, ticket: str, subject_mode: str = "synthetic") -> str:
    # ANKLE-GATE: real-mode links carry m=real so /sign renders the real-subject form. The
    # HMAC ticket itself binds subject_ref only; the mode is display + form-carry, re-validated
    # server-side on every use (store.create refuses real_self for synthetic registrations).
    url = f"/sign?subject_ref={quote(subject_ref, safe='')}&t={quote(ticket, safe='')}"
    if subject_mode == "real":
        url += "&m=real"
    return url
