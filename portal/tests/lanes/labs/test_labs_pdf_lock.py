"""Bug scan 2026-11-22, S4: the PDF library is only ever entered under one lock.

pypdfium2 must not be entered from two threads at once. balm.core.docread
guards its use with a lock; Labs opened PDFs outside it, so two lab reports
read by the two job workers at the same moment killed the server process.

Three checks:
  - structural: no module under balm/ uses the library outside docread's lock
    (read from the source, so a module added later is held to it too);
  - at run time: every call into the library made by Labs and by docread is
    made while that lock is held;
  - the crash itself: two threads reading lab PDFs at once, in a process of
    their own, which must end normally.
"""
from __future__ import annotations

import ast
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
BALM = ROOT / "balm"
CORPUS = Path(__file__).parent / "corpus"
LIB = "pypdfium2"
LOCK_HOME = "balm.core.docread"           # the module that owns the lock
LOCK_PUBLIC = "PDFIUM_LOCK"               # the name other modules take it by
LOCK_PRIVATE = "_PDFIUM_LOCK"             # docread's own name for it


# ---------------------------------------------------------------- the checker
def _module_name(rel: str) -> str:
    return rel[:-3].replace("/", ".").removesuffix(".__init__")


def _absolute(node: ast.ImportFrom, module: str) -> str:
    """The module an ImportFrom names, with a relative import made absolute."""
    if not node.level:
        return node.module or ""
    base = module.split(".")[:-node.level]
    return ".".join(base + ([node.module] if node.module else []))


def _names(target) -> list[str]:
    if isinstance(target, ast.Name):
        return [target.id]
    if isinstance(target, (ast.Tuple, ast.List)):
        return [n for t in target.elts for n in _names(t)]
    if isinstance(target, ast.Starred):
        return _names(target.value)
    return []


def offences(source: str, rel: str) -> list[str]:
    """Every use of the PDF library in one module that is not under the lock.

    The library's names (what the module imports from it) and every object
    made from them (a name assigned, looped over or `with`-bound from a call,
    attribute or item of one) may only be touched inside `with <the lock>:`.
    A function whose every call in the module is under the lock runs under
    its caller's lock and is not looked into; it must be private to the
    module. Importing the library by a string is refused outright.
    """
    tree = ast.parse(source)
    module = _module_name(rel)
    out: list[str] = []
    aliases: set[str] = set()         # names bound to the library or to something in it
    locks: set[str] = set()           # names bound to the lock itself
    lock_modules: set[str] = set()    # expressions that are the docread module
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for a in node.names:
                if a.name == LIB or a.name.startswith(LIB + "."):
                    aliases.add(a.asname or LIB)
                if a.name == LOCK_HOME:
                    lock_modules.add(a.asname or LOCK_HOME)
        elif isinstance(node, ast.ImportFrom):
            src = _absolute(node, module)
            for a in node.names:
                if src == LIB or src.startswith(LIB + "."):
                    if a.name == "*":
                        out.append(f"{rel}:{node.lineno}: star import from {LIB}")
                    aliases.add(a.asname or a.name)
                if src == LOCK_HOME and a.name == LOCK_PUBLIC:
                    locks.add(a.asname or a.name)
                if f"{src}.{a.name}" == LOCK_HOME:
                    lock_modules.add(a.asname or a.name)
        elif isinstance(node, ast.Call):
            for arg in list(node.args) + [k.value for k in node.keywords]:
                if isinstance(arg, ast.Constant) and isinstance(arg.value, str) and (
                        arg.value == LIB or arg.value.startswith(LIB + ".")):
                    out.append(f"{rel}:{node.lineno}: {LIB} imported by a string")
    if module == LOCK_HOME:
        locks |= {LOCK_PRIVATE, LOCK_PUBLIC}
    if not aliases:
        return out

    def is_lock(expr) -> bool:
        if isinstance(expr, ast.Name):
            return expr.id in locks
        return (isinstance(expr, ast.Attribute) and expr.attr == LOCK_PUBLIC
                and ast.unparse(expr.value) in lock_modules)

    functions = {n.name: n for n in tree.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))}
    scopes = [tree] + [n for n in ast.walk(tree)
                       if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda))]

    def own_nodes(scope):
        """The nodes of one scope, not those of a function defined inside it."""
        todo = list(ast.iter_child_nodes(scope))
        while todo:
            node = todo.pop()
            yield node
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
                todo.extend(ast.iter_child_nodes(node))

    def tainted_in(scope) -> set[str]:
        tainted: set[str] = set()

        def from_library(expr) -> bool:
            if isinstance(expr, ast.Name):
                return expr.id in aliases or expr.id in tainted
            if isinstance(expr, (ast.Attribute, ast.Subscript, ast.Starred, ast.Await)):
                return from_library(expr.value)
            if isinstance(expr, ast.Call):
                return from_library(expr.func)
            if isinstance(expr, ast.NamedExpr):
                return from_library(expr.value)
            if isinstance(expr, ast.IfExp):
                return from_library(expr.body) or from_library(expr.orelse)
            return False

        for _ in range(8):
            before = len(tainted)
            for node in own_nodes(scope):
                if isinstance(node, ast.Assign) and from_library(node.value):
                    tainted.update(n for t in node.targets for n in _names(t))
                elif isinstance(node, ast.AnnAssign) and node.value is not None and from_library(node.value):
                    tainted.update(_names(node.target))
                elif isinstance(node, (ast.For, ast.AsyncFor, ast.comprehension)) and from_library(node.iter):
                    tainted.update(_names(node.target))
                elif isinstance(node, ast.withitem) and node.optional_vars is not None and from_library(
                        node.context_expr):
                    tainted.update(_names(node.optional_vars))
                elif isinstance(node, ast.NamedExpr) and from_library(node.value):
                    tainted.update(_names(node.target))
            if len(tainted) == before:
                break
        return tainted

    # walk every scope once, noting for each node whether a lock is held
    uses: list[tuple] = []        # (scope, name node, held)
    calls: dict[str, list] = {}   # module function -> [(scope, held)]
    loose: list[tuple] = []       # a module function used other than by calling it

    def walk(node, scope, held: bool):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)) and node is not scope:
            return                # its own scope: a lock held around a definition is not held in a call
        if isinstance(node, (ast.With, ast.AsyncWith)):
            for item in node.items:
                walk(item, scope, held)
            inner = held or any(is_lock(i.context_expr) for i in node.items)
            for child in node.body:
                walk(child, scope, inner)
            return
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in functions:
            calls.setdefault(node.func.id, []).append((scope, held))
            for child in list(node.args) + [k.value for k in node.keywords]:
                walk(child, scope, held)
            return
        if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load):
            if node.id in functions:
                loose.append((scope, node))
            uses.append((scope, node, held))
        for child in ast.iter_child_nodes(node):
            walk(child, scope, held)

    for scope in scopes:
        for child in ast.iter_child_nodes(scope):
            walk(child, scope, False)

    # functions that only ever run under a caller's lock
    under_lock: set[str] = set()
    for _ in range(len(functions) + 1):
        grew = False
        for name, sites in calls.items():
            if name in under_lock or name.startswith("__") or not name.startswith("_"):
                continue
            if any(node.id == name for _scope, node in loose):
                continue
            if all(held or getattr(scope, "name", None) in under_lock for scope, held in sites):
                under_lock.add(name)
                grew = True
        if not grew:
            break

    taint = {id(scope): tainted_in(scope) for scope in scopes}
    for scope, node, held in uses:
        if held or getattr(scope, "name", None) in under_lock:
            continue
        if node.id in aliases or node.id in taint[id(scope)]:
            what = "the library" if node.id in aliases else "an object of the library"
            out.append(f"{rel}:{node.lineno}: `{node.id}` ({what}) is used outside `with {LOCK_PUBLIC}:`")
    # a function that runs under its caller's lock stays inside its module
    for name in sorted(under_lock):
        for other_rel, other in _balm_trees():
            if other_rel != rel and _reaches_into(other, _module_name(other_rel), module, name):
                out.append(f"{other_rel}: uses `{name}` of {rel}, which runs under its caller's lock")
    return out


def _reaches_into(tree, own_module: str, module: str, name: str) -> bool:
    """Does this other module import `name` from `module`, or take it as an
    attribute of `module`?"""
    bound: set[str] = set()       # what this file calls `module`
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            bound.update(a.asname or a.name for a in node.names if a.name == module)
        elif isinstance(node, ast.ImportFrom):
            src = _absolute(node, own_module)
            for a in node.names:
                if src == module and a.name in (name, "*"):
                    return True
                if f"{src}.{a.name}" == module:
                    bound.add(a.asname or a.name)
    return any(isinstance(node, ast.Attribute) and node.attr == name and ast.unparse(node.value) in bound
               for node in ast.walk(tree))


_SOURCES: list[tuple[str, str]] = []
_TREES: list[tuple[str, ast.AST]] = []


def _balm_modules() -> list[tuple[str, str]]:
    if not _SOURCES:
        _SOURCES.extend((p.relative_to(ROOT).as_posix(), p.read_text(encoding="utf-8"))
                        for p in sorted(BALM.rglob("*.py")))
    return _SOURCES


def _balm_trees() -> list[tuple[str, ast.AST]]:
    if not _TREES:
        _TREES.extend((rel, ast.parse(source)) for rel, source in _balm_modules())
    return _TREES


# ----------------------------------------------------------------- structural
def test_no_module_under_balm_uses_the_pdf_library_outside_the_lock():
    users, found = [], []
    for rel, source in _balm_modules():
        if LIB in source:
            users.append(rel)
        found += offences(source, rel)
    assert found == []
    # the scan looked at the modules that use the library (it is not passing on nothing)
    assert "balm/core/docread.py" in users and "balm/lanes/labs/engine/pdf_text.py" in users


def test_the_lock_is_one_object_under_both_names():
    import threading
    from balm.core import docread
    from balm.lanes.labs.engine import pdf_text
    assert docread.PDFIUM_LOCK is docread._PDFIUM_LOCK
    assert pdf_text.PDFIUM_LOCK is docread.PDFIUM_LOCK
    assert isinstance(docread.PDFIUM_LOCK, type(threading.Lock()))


OFFENDERS = {
    "what Labs did (pdf_text.pdf_pages before the fix)": '''
        import pypdfium2 as pdfium

        def pdf_pages(data):
            pdf = pdfium.PdfDocument(data)
            try:
                pages = []
                for page in pdf:
                    tp = page.get_textpage()
                    pages.append(tp.get_text_bounded())
                return pages
            finally:
                pdf.close()
        ''',
    "a lock of its own": '''
        import threading
        import pypdfium2
        MY_LOCK = threading.Lock()

        def count(data):
            with MY_LOCK:
                return len(pypdfium2.PdfDocument(data))
        ''',
    "a lock that only has the right name": '''
        import threading
        import pypdfium2
        PDFIUM_LOCK = threading.Lock()

        def count(data):
            with PDFIUM_LOCK:
                return len(pypdfium2.PdfDocument(data))
        ''',
    "opened under the lock, read after it": '''
        import pypdfium2 as pdfium
        from balm.core.docread import PDFIUM_LOCK

        def first_page(data):
            with PDFIUM_LOCK:
                pdf = pdfium.PdfDocument(data)
            return pdf[0].get_textpage().get_text_bounded()
        ''',
    "a page handed to a helper that is also called without the lock": '''
        import pypdfium2 as pdfium
        from balm.core import docread

        def _text(page):
            return page.get_textpage().get_text_bounded()

        def first(data):
            with docread.PDFIUM_LOCK:
                pdf = pdfium.PdfDocument(data)
                page = pdf[0]
                return _text(page)

        def again(page):
            return _text(page)

        def second(data):
            with docread.PDFIUM_LOCK:
                pdf = pdfium.PdfDocument(data)
            page = pdf[1]
            return again(page)
        ''',
    "a from-import used bare": '''
        from pypdfium2 import PdfDocument

        def pages(data):
            return len(PdfDocument(data))
        ''',
    "the raw bindings": '''
        import pypdfium2.raw as pdfium_c

        def version():
            return pdfium_c.FPDF_GetLastError()
        ''',
    "imported by a string": '''
        import importlib

        def pages(data):
            return len(importlib.import_module("pypdfium2").PdfDocument(data))
        ''',
    "a function defined under the lock and run later": '''
        import pypdfium2 as pdfium
        from balm.core.docread import PDFIUM_LOCK

        def reader(data):
            with PDFIUM_LOCK:
                def read():
                    return len(pdfium.PdfDocument(data))
            return read
        ''',
}

def test_a_helper_that_runs_under_its_callers_lock_cannot_be_taken_from_another_module():
    from balm.core import docread
    assert callable(docread._pdf_page), "the helper this test is about"
    for reach in ("from balm.core.docread import _pdf_page\n",
                  "from balm.core import docread\n\ndef f(pdf):\n    return docread._pdf_page(pdf, 0, 0, bool)\n",
                  "import balm.core.docread as d\n\ndef f(pdf):\n    return d._pdf_page(pdf, 0, 0, bool)\n",
                  "from ...core.docread import _pdf_page\n"):
        assert _reaches_into(ast.parse(reach), "balm.lanes.example.reader", "balm.core.docread", "_pdf_page"), reach
    for fine in ("from balm.core import docread\n\ndef f(d):\n    return docread.open_document(d)\n",
                 "max_pdf_pages = 3\n\ndef _pdf_page():\n    return max_pdf_pages\n"):
        assert not _reaches_into(ast.parse(fine), "balm.lanes.example.reader", "balm.core.docread", "_pdf_page"), fine


CLEAN = {
    "the whole read under the lock": '''
        import pypdfium2 as pdfium
        from balm.core.docread import PDFIUM_LOCK

        def pdf_pages(data):
            with PDFIUM_LOCK:
                pdf = pdfium.PdfDocument(data)
                try:
                    texts = [page.get_textpage().get_text_bounded() for page in pdf]
                finally:
                    pdf.close()
            return [t.splitlines() for t in texts]
        ''',
    "by the module, with a helper that only runs under the lock": '''
        import pypdfium2 as pdfium
        from balm.core import docread

        def _text(page):
            return page.get_textpage().get_text_bounded()

        def first(data):
            with docread.PDFIUM_LOCK:
                pdf = pdfium.PdfDocument(data)
                try:
                    return _text(pdf[0])
                finally:
                    pdf.close()
        ''',
    "a module that does not use the library": '''
        import threading

        def pdf_words():
            return "pdfium is mentioned here and nowhere used"
        ''',
}


@pytest.mark.parametrize("case", sorted(OFFENDERS))
def test_the_structural_check_catches(case):
    found = offences(textwrap.dedent(OFFENDERS[case]), "balm/lanes/example/reader.py")
    assert found, f"not caught: {case}"


@pytest.mark.parametrize("case", sorted(CLEAN))
def test_the_structural_check_passes(case):
    assert offences(textwrap.dedent(CLEAN[case]), "balm/lanes/example/reader.py") == []


def test_the_structural_check_fails_on_labs_as_it_was_released():
    """The module as tag prod-20261111 had it (its PDF part, word for word)."""
    released = '''
        import re

        import pypdfium2 as pdfium

        from .rows import DocText


        def pdf_pages(data: bytes) -> list[list[str]]:
            """Split each page's text layer into lines. Raises ValueError on bad PDF."""
            pdf = pdfium.PdfDocument(data)
            try:
                pages: list[list[str]] = []
                for page in pdf:
                    tp = page.get_textpage()
                    try:
                        text = tp.get_text_bounded()
                    finally:
                        tp.close()
                    lines = [ln.strip() for ln in re.split(r"[\\r\\n]+", text or "")]
                    pages.append([ln for ln in lines if ln])
                    page.close()
                return pages
            finally:
                pdf.close()
        '''
    found = offences(textwrap.dedent(released), "balm/lanes/labs/engine/pdf_text.py")
    assert len(found) >= 5 and all("outside `with PDFIUM_LOCK:`" in line for line in found), found


# ------------------------------------------------------------------ run time
def test_every_call_into_the_pdf_library_is_made_with_the_lock_held(harness, monkeypatch):
    """Labs (its text reader and a whole intake job) and docread (reading and
    drawing a page), with the library's own entry points watching the lock."""
    import pypdfium2 as pdfium
    from balm.core import docread
    from balm.lanes.labs.engine import pdf_text
    from .conftest import wait_job

    seen: list[tuple[str, bool]] = []

    def watch(cls, name):
        real = getattr(cls, name)

        def watched(self, *args, **kwargs):
            seen.append((f"{cls.__name__}.{name}", docread.PDFIUM_LOCK.locked()))
            return real(self, *args, **kwargs)
        monkeypatch.setattr(cls, name, watched)

    for cls, names in ((pdfium.PdfDocument, ("__init__", "__len__", "__getitem__", "__iter__", "close")),
                       (pdfium.PdfPage, ("get_textpage", "get_size", "render", "close")),
                       (pdfium.PdfTextPage, ("get_text_bounded", "close"))):
        for name in names:
            watch(cls, name)

    data = (CORPUS / "B-labcorp-cbc.pdf").read_bytes()
    assert len(pdf_text.pdf_pages(data)) == 2
    assert pdf_text.has_text_layer(data) and pdf_text.to_doc_text(data).n_pages == 2
    labs_calls = len(seen)
    assert labs_calls >= 20

    ac = harness.login("member")
    harness.fake_ai.fail_next = True      # the parser alone is enough here
    r = ac.upload("/api/labs/upload", files=[("files", ("cbc.pdf", data, "application/pdf"))])
    assert wait_job(ac, r.json()["data"][0]["job_id"])["status"] == "done"
    assert len(seen) > labs_calls, "the intake job reads the PDF through the same reader"

    opened = docread.open_document(data, ocr=docread.Ocr(tesseract=False))
    assert opened.readable and opened.page_count == 2
    assert docread.render_preview(data, page=1)
    assert {name for name, _ in seen} >= {"PdfDocument.__init__", "PdfDocument.close", "PdfPage.get_textpage",
                                          "PdfPage.render", "PdfTextPage.get_text_bounded"}
    assert [name for name, held in seen if not held] == []
    assert not docread.PDFIUM_LOCK.locked(), "nothing leaves the lock held"


def test_a_bad_pdf_still_raises_and_lets_the_lock_go():
    from balm.core import docread
    from balm.lanes.labs.engine import pdf_text
    with pytest.raises(Exception):
        pdf_text.pdf_pages(b"%PDF-1.4 this is not a PDF")
    assert pdf_text.has_text_layer(b"not a pdf at all") is False
    assert not docread.PDFIUM_LOCK.locked()
    assert pdf_text.pdf_pages((CORPUS / "A-portal-cmp.pdf").read_bytes())      # and the next read works


# ------------------------------------------------------------------ the crash
_TWO_READERS = '''
import sys, threading, time
from pathlib import Path
from balm.lanes.labs.engine import pdf_text
from balm.core import docread

files = [p.read_bytes() for p in sorted(Path(sys.argv[1]).glob("*.pdf"))]
assert len(files) >= 5
stop = time.time() + float(sys.argv[2])
counts = [0, 0, 0]

def labs(slot):
    i = slot
    while time.time() < stop:
        assert pdf_text.pdf_pages(files[i % len(files)])
        i += 1
        counts[slot] += 1

def records(slot):
    i = 0
    while time.time() < stop:
        assert docread.open_document(files[i % len(files)], ocr=docread.Ocr(tesseract=False)).readable
        i += 1
        counts[slot] += 1

threads = [threading.Thread(target=labs, args=(0,)), threading.Thread(target=labs, args=(1,)),
           threading.Thread(target=records, args=(2,))]
[t.start() for t in threads]
[t.join() for t in threads]
assert all(c >= 20 for c in counts), counts
print("SURVIVED", counts, flush=True)
'''


def test_two_lab_pdfs_read_at_once_do_not_kill_the_process(tmp_path):
    """Two job workers each reading a lab PDF, beside a Records read, for two
    seconds, in a process of their own (a crash here would take the test run
    with it). Before the fix this process died with a segmentation fault or
    an abort within the first few reads."""
    script = tmp_path / "two_readers.py"
    script.write_text(_TWO_READERS)
    run = subprocess.run([sys.executable, str(script), str(CORPUS), "2.0"], cwd=ROOT, capture_output=True,
                         text=True, timeout=120, env={"PYTHONPATH": str(ROOT), "PYTHONDONTWRITEBYTECODE": "1",
                                                      "PATH": "/usr/bin:/bin", "TMPDIR": str(tmp_path)})
    assert run.returncode == 0, f"the process died (exit {run.returncode}): {run.stderr[-400:]}"
    assert "SURVIVED" in run.stdout
