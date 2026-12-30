#!/usr/bin/env python3
"""V-FIXJS-D labs mutant kit.

Each mutant re-introduces ONE of the crash-class guards the seat fixed, on a
PRIVATE rsync copy under tmp/V-FIXJS-D/ (never in place), and must be KILLED
by the browser-strict node suite (`node --test tests/js/labs`). The strict kit
domstub throws where a real DOM throws, so a live mutant = a page that crashes
in a real browser.

Run: .venv/bin/python tests/js/labs/mutants.py
Exit 0 iff the unmutated control passes AND every mutant is killed.
"""
import os
import subprocess
import sys

ROOT = "<ROOT>"
TMP = os.path.join(ROOT, "tmp", "V-FIXJS-D")
PAGE = "static/lanes/labs/page.js"
LANE_TESTS = "tests/js/labs"

MUTANTS = [
    ("L1", "mount el.clear() re-add (F-ORCH-1: HTMLElement has no .clear)",
     "    el.replaceChildren();",
     "    el.clear();"),
    ("L2", "unmount root.clear() re-add",
     "    if (root) root.replaceChildren();",
     "    if (root) root.clear();"),
    ("L3", "null child passed to replaceChildren (fresh-account guard removed)",
     "    node.replaceChildren(...kids);",
     "    node.replaceChildren(...kids, null);"),
    ("L4", "onclick attribute re-add (kit h() refuses on*; mount must throw)",
     'const uploadBtn = h("button", { class: "btn btn-primary", type: "button" }, "Upload a lab report");\n    uploadBtn.addEventListener("click", () => pickFiles());',
     'const uploadBtn = h("button", { class: "btn btn-primary", type: "button", onclick: () => pickFiles() }, "Upload a lab report");'),
    ("L5", "degraded banner root.prepend revert (strict stub has no prepend)",
     "    root.insertBefore(host, root.firstChild);",
     "    root.prepend(host);"),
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
    control = os.path.join(TMP, "mut-labs-control")
    rsync_copy(control)
    rc = run_tests(control)
    print(f"control (unmutated): {'PASS' if rc == 0 else 'FAIL'} rc={rc}")
    if rc != 0:
        return 1
    all_killed = True
    for mid, desc, old, new in MUTANTS:
        dst = os.path.join(TMP, f"mut-labs-{mid.lower()}")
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
