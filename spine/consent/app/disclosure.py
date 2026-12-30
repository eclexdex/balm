"""Versioned consent disclosure text (what the signer is shown). Hash-pinned into every chain event.

Plain language, honest about consequences: genome_analysis is the scope the case cannot start
without (it is the FSM P0->P1 intake_complete predicate), and withdrawal does not erase history
(the ledger is append-only by design).

v0.2 (ANKLE-GATE round 4): scope grammar gains real_self, offered ONLY to real-subject
registrations (subject_mode=real). Synthetic fixtures are offered the four v0.1 scopes only, so
synthetic records, labels and behavior are unchanged. The disclosure hash below changes because
the scope catalogue changed; every chain event pins the version+sha that was actually shown.
"""
from __future__ import annotations

import hashlib
import json

DISCLOSURE_VERSION = "balm-consent-v0.2-subject-mode"
TITLE = "Consent to take part in BALM"
SYNTH_BANNER = ("SYNTHETIC TEST ENVIRONMENT - do not enter a real name or real health information. "
                "Typed names must start with SYN.")
REAL_BANNER = ("REAL-SUBJECT CONSENT - you are consenting as yourself, a real person. Your data is "
               "processed under the BALM covenant: analysis runs on local, operator-controlled "
               "systems only; it is never sent to a public cloud model service.")
INTRO = ("BALM is a research case-review system. Software helps organize your case, and a human "
         "reviews every result before anything is shown to you. You choose which parts you allow, "
         "and you can say no to any of them.")
SCOPE_TEXT = {
    "interview": ("Interview",
                  "An AI interview assistant that runs on BALM's own servers (not a public cloud "
                  "service) may ask about your health history and record your answers."),
    "genome_analysis": ("Genome analysis",
                        "BALM software may analyze your genetic data to look for variants related "
                        "to your condition. Your case cannot start without this one."),
    "literature": ("Literature search",
                   "Details of your case, without your name, may be used to search published "
                   "medical research."),
    "results_display": ("Results display",
                        "Findings may be shown to you and your care team in the BALM app, after a "
                        "human has reviewed them."),
    "real_self": ("Consent as myself (real subject)",
                  "This confirms you are a real person consenting for yourself - not a synthetic "
                  "test fixture - and that the case will run in real-subject mode under the BALM "
                  "covenant (local-only analysis). A real case cannot start without this."),
}
WITHDRAW = ("You can withdraw this consent at any time. Withdrawal stops further use from that "
            "moment. The record that you consented, and that you withdrew, is kept and cannot be "
            "erased, so that every use can be audited.")
ESIGN = "I agree to sign electronically. Typing my name below is my signature."


def _bundle() -> dict:
    return {"version": DISCLOSURE_VERSION, "title": TITLE, "banner": SYNTH_BANNER, "intro": INTRO,
            "scopes": SCOPE_TEXT, "withdraw": WITHDRAW, "esign": ESIGN}


DISCLOSURE_SHA256 = hashlib.sha256(json.dumps(_bundle(), sort_keys=True).encode()).hexdigest()
