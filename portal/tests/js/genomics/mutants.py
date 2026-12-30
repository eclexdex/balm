#!/usr/bin/env python3
"""V-FIXJS-D genomics mutant kit.

Each mutant re-introduces ONE of the crash-class guards the seat fixed, on a
PRIVATE rsync copy under tmp/V-FIXJS-D/ (never in place), and must be KILLED
by the browser-strict node suite (`node --test tests/js/genomics`). The strict
kit domstub's querySelector sees DESCENDANTS only (like a real DOM), so the
self-querySelector regressions crash here exactly as they did in real Chrome.

Run: .venv/bin/python tests/js/genomics/mutants.py
Exit 0 iff the unmutated control passes AND every mutant is killed.
"""
import os
import subprocess
import sys

ROOT = "<ROOT>"
TMP = os.path.join(ROOT, "tmp", "V-FIXJS-D")
PAGE = "static/lanes/genomics/page.js"
LANE_TESTS = "tests/js/genomics"

MUTANTS = [
    ("G1", "F-ORCH-2 re-add: renderSeq self-querySelector null host + childElementCount",
     '  const host = panels.seq; // panel itself carries .g-seq (F-ORCH-2 crash was querySelector -> null)\n  if (host.children.length) return;',
     '  const host = panels.seq.querySelector(".g-seq");\n  if (host.childElementCount) return;'),
    ("G2", "PGx self-querySelector re-add (QG-R11 null host on tab click)",
     "  const host = panels.pgx; // the panel ITSELF carries .g-pgx (QG-R11: querySelector sees descendants only)",
     '  const host = panels.pgx.querySelector(".g-pgx");'),
    ("G3", "RNA self-querySelector re-add (QG-R11 null host on tab click)",
     '  const host = panels.rna; // panel itself carries .g-rna (same QG-R11 class)',
     '  const host = panels.rna.querySelector(".g-rna");'),
    ("G4", "rna-detail guard/create removed (null deref after re-render race)",
     '  let host = panels.rna.querySelector(".g-rna-detail");\n  if (!host) {\n    host = el("stack g-rna-detail");\n    panels.rna.append(host);\n  }',
     '  const host = panels.rna.querySelector(".g-rna-detail");'),
    ("G5", "CSP inline style= re-add on virtual-scroll pads (QG-R12)",
     '  const padTop = h("div", { class: "g-pad" });\n  padTop.style.height = `${win.padTop}px`;\n  const padBot = h("div", { class: "g-pad" });\n  padBot.style.height = `${win.padBottom}px`;',
     '  const padTop = h("div", { class: "g-pad", style: `height:${win.padTop}px` });\n  const padBot = h("div", { class: "g-pad", style: `height:${win.padBottom}px` });'),
]


def rsync_copy(dst):
    subprocess.run(["rsync", "-a", "--delete", f"{ROOT}/static/", f"{dst}/static/"],
                   check=True)
    subprocess.run(["rsync", "-a", "--delete", f"{ROOT}/tests/", f"{dst}/tests/"],
                   check=True)
    # Copies live under tmp/V-FIXJS-D/ whose package.json declares
    # "type":"commonjs" (predecessor's puppeteer project) — that would make the
    # copied .js files CommonJS. ROOT itself has no package.json, so node's
    # syntax detection treats them as ESM; pin the same behaviour here.
    open(os.path.join(dst, "package.json"), "w", encoding="utf-8").write(
        '{"type":"module"}\n')


def run_tests(dst):
    p = subprocess.run(["node", "--test", LANE_TESTS], cwd=dst,
                       capture_output=True, text=True)
    return p.returncode


def main() -> int:
    control = os.path.join(TMP, "mut-genomics-control")
    rsync_copy(control)
    rc = run_tests(control)
    print(f"control (unmutated): {'PASS' if rc == 0 else 'FAIL'} rc={rc}")
    if rc != 0:
        return 1
    all_killed = True
    for mid, desc, old, new in MUTANTS:
        dst = os.path.join(TMP, f"mut-genomics-{mid.lower()}")
        rsync_copy(dst)
        path = os.path.join(dst, PAGE)
        src = open(path, encoding="utf-8").read()
        n = src.count(old)
        if n != 1:
            print(f"{mid} {desc}: PATTERN-ERROR count={n}")
            all_killed = False
            continue
        open(path, "w", encoding="utf-8").write(src.replace(old, new))
        rc = run_tests(dst)
        killed = rc != 0
        print(f"{mid} {desc}: {'KILLED' if killed else 'ALIVE'} rc={rc}")
        all_killed = all_killed and killed
    print("ALL KILLED" if all_killed else "NOT ALL KILLED")
    return 0 if all_killed else 1


if __name__ == "__main__":
    raise SystemExit(main())
