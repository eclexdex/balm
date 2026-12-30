#!/usr/bin/env python3
"""Prove on this server that every AI feature of the portal works.

    cd /opt/balm/current
    sudo -u balm .venv/bin/python -m deploy.ai_selfcheck --env-file /etc/balm/balm.env

What it does
  * Reads the env file the portal uses (model gate address, key file, model
    aliases, literature service, environment name), so the checks a production
    server applies (each alias answered by its own gate deployment) are active.
  * Points the data directory AND the master key at a fresh temporary folder.
    The real database, files, audit log and master key are never opened. It
    refuses to run when that folder would resolve inside the real data directory.
  * Builds the application in-process (no listener, no sign-in to the running
    portal), creates one synthetic person and one synthetic operator inside the
    temporary instance with the application's own functions, allows the consents
    and loads small synthetic records (a visit, a medicine, a problem, lab
    values, a lab report as PDF and as a picture, one synthetic DICOM picture).
  * Calls every feature that uses a model or the literature service through the
    application's own routes and jobs, with the real gate, one feature at a time.
  * Prints one table (or --json) and exits 0 only when no feature failed.
  * Deletes the temporary folder at the end, also on failure or Ctrl-C.

Exit codes: 0 every feature that ran is usable; 1 at least one feature failed;
2 refused or could not start (bad env file, unsafe temporary folder, bad
option); 130 interrupted.

Synthetic data only. The gate key is read by the application's own client and
is never printed; a last filter removes it from all output should any message
ever carry it. This module imports nothing from the QA harness (balm.testing
does not ship).
"""
from __future__ import annotations

import sys

if __name__ == "__main__":
    sys.dont_write_bytecode = True  # a release tree is read-only and checksum-verified

import argparse  # noqa: E402
import io  # noqa: E402
import json  # noqa: E402
import os  # noqa: E402
import re  # noqa: E402
import secrets  # noqa: E402
import shutil  # noqa: E402
import signal  # noqa: E402
import tempfile  # noqa: E402
import threading  # noqa: E402
import time  # noqa: E402
import warnings  # noqa: E402
from dataclasses import dataclass, field  # noqa: E402
from pathlib import Path  # noqa: E402
from typing import Callable  # noqa: E402



def _drop_own_bytecode() -> None:
    """`python -m` compiles this module before its first line runs. For the
    service user a release tree is read-only and nothing is written; run as
    root, it would leave deploy/__pycache__ behind, and the release membership
    check (deploy/release.py verify_tree) refuses a tree with a file it does
    not list. So in a release tree this module removes its own cache file."""
    cached = getattr(globals().get("__spec__"), "cached", None)
    root = Path(__file__).resolve().parents[1]
    if not cached or not (root / "RELEASE-MANIFEST.json").is_file():
        return  # a source checkout keeps its caches
    try:
        Path(cached).unlink()
        Path(cached).parent.rmdir()  # only when nothing else is in it
    except OSError:
        pass


if __name__ == "__main__":
    _drop_own_bytecode()

TMP_PREFIX = "balm-ai-selfcheck-"
OK, FAIL, OFF, SKIPPED = "ok", "FAIL", "off", "skipped"
EXIT_OK, EXIT_FAILED, EXIT_REFUSED, EXIT_INTERRUPTED = 0, 1, 2, 130
MAX_INFLIGHT = 2            # outbound calls in flight at once (the app itself runs one at a time)
JOB_TIMEOUT_S = 1200.0      # one background job of an ordinary feature
SWARM_TIMEOUT_S = 2700.0    # the full swarm run
_ENV_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*\Z")


class Refused(Exception):
    """The self-check will not start (exit 2). The text is safe to print."""


class Interrupted(BaseException):
    """SIGTERM / SIGHUP: unwind through the cleanup like Ctrl-C does."""


# ====================================================================== env
def read_env_file(path) -> dict[str, str]:
    """NAME=value pairs of a systemd EnvironmentFile (the portal's env file).
    Comment lines (# or ;) and blank lines are skipped; one pair of matching
    quotes around a value is removed. Nothing is expanded or executed."""
    values: dict[str, str] = {}
    for raw in Path(path).read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line[0] in "#;":
            continue
        name, sep, value = line.partition("=")
        name = name.strip()
        if not sep or not _ENV_NAME.match(name):
            continue
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            quote, value = value[0], value[1:-1]
            if quote == '"':
                value = value.replace('\\"', '"').replace("\\\\", "\\")
        values[name] = value
    return values


def is_inside(path, parent) -> bool:
    """True when `path` resolves to `parent` or to somewhere under it."""
    child, top = Path(path).resolve(), Path(parent).resolve()
    return child == top or top in child.parents


def make_tmp(real_data_dir: str, tmp_root: str | None = None) -> Path:
    """A fresh 0700 folder for the temporary instance. Refuses (before anything
    is created) when it would land inside the real data directory."""
    root = Path(tmp_root or tempfile.gettempdir())
    if not root.is_dir():
        raise Refused(f"temporary folder parent does not exist: {root}")
    if is_inside(root, real_data_dir):
        raise Refused("the temporary folder would be inside the real data directory "
                      f"({Path(real_data_dir).resolve()}); set TMPDIR or --tmp-root to a folder outside it")
    tmp = Path(tempfile.mkdtemp(prefix=TMP_PREFIX, dir=str(root)))
    if is_inside(tmp, real_data_dir):  # a symlinked parent: checked again on the real path
        shutil.rmtree(tmp, ignore_errors=True)
        raise Refused("the temporary folder resolves inside the real data directory")
    return tmp


def build_settings(env_values: dict[str, str], tmp: Path):
    """The portal's Settings from the env file, with the data directory and the
    master key replaced by the temporary ones. Only the application's own
    variables are taken; BALM_* variables of the calling shell are dropped."""
    from balm.core.config import ENV_DEFAULTS, ConfigError, Settings

    data = tmp / "data"
    data.mkdir(mode=0o700)
    key = tmp / "master.key"
    fd = os.open(key, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o400)
    with os.fdopen(fd, "wb") as stream:
        stream.write(secrets.token_bytes(32))
    for name in [n for n in os.environ if n.startswith("BALM_")]:
        del os.environ[name]
    for name, _default in ENV_DEFAULTS:
        if name in env_values:
            os.environ[name] = env_values[name]
    os.environ["BALM_DATA_DIR"] = str(data)
    os.environ["BALM_MASTER_KEY_FILE"] = str(key)
    os.environ["BALM_ANCHOR_MODE"] = "prepare"  # nothing here may ever broadcast
    try:
        settings = Settings.from_env()
    except (ConfigError, ValueError) as exc:
        raise Refused(f"the env file does not give a startable configuration: {exc}") from None
    if not is_inside(settings.data_dir, tmp) or not is_inside(settings.master_key_file, tmp):
        raise Refused("internal: the temporary instance is not confined to its folder")
    return settings


# ================================================================= recorder
@dataclass
class Call:
    """One outbound request through the application's egress choke point."""
    service: str                 # gate | literature | speech | other
    op: str                      # chat | embed | health | search | similar | doc | cite | stats ...
    seconds: float
    reached: bool                # an answer came back from the service
    ok: bool
    alias: str | None = None     # the model alias the application asked for
    model: str | None = None     # the model the gate says answered
    deployment: str | None = None  # the gate deployment that answered (x-litellm-model-id)
    tokens_in: int = 0
    tokens_out: int = 0
    finish: str | None = None
    problem: str | None = None

    def as_dict(self) -> dict:
        return {k: v for k, v in self.__dict__.items() if v not in (None, "")}


_NOT_SENT = ("gate unreachable", "AI service not configured", "AI base URL is not configured",
             "invalid service", "service request is too large")


class Recorder:
    """Stands in front of balm.core.ai._request (THE single outbound HTTP core):
    passes every call through unchanged, keeps at most `max_inflight` in flight
    and notes what came back. It decides nothing: whether a feature worked is
    read from the application's own answer."""

    def __init__(self, ai_mod, settings, max_inflight: int = MAX_INFLIGHT):
        self._ai = ai_mod
        self._real = ai_mod._request
        self._settings = settings
        self._gate = threading.BoundedSemaphore(max(1, int(max_inflight)))
        self._lock = threading.Lock()
        self.calls: list[Call] = []
        self.inflight = 0
        self.peak_inflight = 0

    def install(self) -> None:
        self._ai._request = self

    def remove(self) -> None:
        if self._ai._request is self:
            self._ai._request = self._real

    def mark(self) -> int:
        with self._lock:
            return len(self.calls)

    def since(self, mark: int) -> list[Call]:
        with self._lock:
            return list(self.calls[mark:])

    def _where(self, url: str) -> tuple[str, str]:
        s = self._settings
        for service, base in (("gate", s.ai_base), ("literature", s.lit_base),
                              ("speech", s.asr_base), ("speech", s.tts_base)):
            base = (base or "").rstrip("/")
            if base and (url == base or url.startswith(base + "/")):
                path = url[len(base):].split("?", 1)[0].strip("/")
                if service == "gate":
                    op = {"v1/chat/completions": "chat", "v1/embeddings": "embed", "v1/rerank": "rerank"}.get(path, path.split("/")[0])
                else:
                    op = path.split("/")[0]
                return service, op or "root"
        return "other", "request"

    def _reached(self, exc: BaseException) -> bool:
        if isinstance(exc, self._ai.EgressRefused):
            return False
        if isinstance(exc, self._ai.AITimeout):
            return True  # connected, then no answer inside the deadline
        return not str(exc).startswith(_NOT_SENT)

    def __call__(self, method, url, **kw):
        service, op = self._where(str(url))
        body = kw.get("json_body")
        alias = body.get("model") if isinstance(body, dict) and isinstance(body.get("model"), str) else None
        with self._gate:
            with self._lock:
                self.inflight += 1
                self.peak_inflight = max(self.peak_inflight, self.inflight)
            t0 = time.monotonic()
            try:
                data = self._real(method, url, **kw)
            except BaseException as exc:
                call = Call(service, op, time.monotonic() - t0, self._reached(exc), False, alias=alias,
                            problem=f"{type(exc).__name__}: {exc}"[:200])
                with self._lock:
                    self.inflight -= 1
                    self.calls.append(call)
                raise
            call = Call(service, op, time.monotonic() - t0, True, True, alias=alias)
            if isinstance(data, dict) and op in ("chat", "embed", "rerank"):
                self._read_gate_reply(call, data)
            with self._lock:
                self.inflight -= 1
                self.calls.append(call)
            return data

    def _read_gate_reply(self, call: Call, data: dict) -> None:
        """What the gate said about a model call (the application applies the
        same checks right after; this only words them for the table)."""
        model = data.get("model")
        call.model = model if isinstance(model, str) else None
        call.deployment = getattr(data, "model_id", None)
        usage = data.get("usage") if isinstance(data.get("usage"), dict) else {}
        for attr, key in (("tokens_in", "prompt_tokens"), ("tokens_out", "completion_tokens")):
            value = usage.get(key)
            setattr(call, attr, value if type(value) is int and value >= 0 else 0)
        if call.op == "rerank":
            meta = data.get("meta") or {}
            units = meta.get("billed_units") if isinstance(meta, dict) else None
            total = units.get("total_tokens") if isinstance(units, dict) else None
            if type(total) is int and total > 0:
                call.tokens_in = total
        if call.op != "chat":
            return
        text = None
        try:
            choice = data["choices"][0]
            call.finish = choice.get("finish_reason")
            text = choice["message"].get("content")
        except (KeyError, IndexError, TypeError, AttributeError):
            call.problem = "the gate returned an invalid completion"
        expected = self._ai.DEPLOYMENT_IDS.get(call.alias or "")
        if call.model != call.alias:
            call.problem = f"the gate answered with model {call.model!r}, not the alias asked for"
        elif self._settings.env == "prod" and expected is not None and call.deployment not in expected:
            allowed = ", ".join(repr(d) for d in expected)
            call.problem = f"answered by deployment {call.deployment!r}; this alias is pinned to {allowed}"
        elif call.finish == "length":
            call.problem = "the reply was cut off (finish_reason length)"
        elif call.problem is None and (not isinstance(text, str) or not text.strip()):
            call.problem = "the reply was empty"
        call.ok = call.problem is None


# ============================================================ synthetic data
LAB_ROWS = (  # name, value, flag, range, unit — every value invented
    ("Glucose", "112", "H", "70-99", "mg/dL"),
    ("Sodium", "140", "", "135-145", "mmol/L"),
    ("Potassium", "4.2", "", "3.5-5.1", "mmol/L"),
    ("Creatinine", "0.92", "", "0.57-1.00", "mg/dL"),
    ("Calcium", "9.4", "", "8.6-10.3", "mg/dL"),
)
LAB_COLLECTED = "2026-09-08"


def lab_report_lines() -> list[str]:
    lines = ["SYNTHETIC SELF-CHECK LABORATORY (not a real report)",
             "PATIENT: SYNTHETIC SELFCHECK PERSON",
             "Collected: 09/08/2026",
             "METABOLIC PANEL"]
    for name, value, flag, rng, unit in LAB_ROWS:
        lines.append(f"{name:<24}{value:>8} {flag:<3}{rng + ' ' + unit:>18}")
    lines += ["H = High   L = Low", "Performed at: Synthetic Self-Check Lab"]
    return lines


def synthetic_pdf(lines: list[str]) -> bytes:
    """A one-page PDF with a real text layer (Courier, no embedded font), written
    by hand so the release needs no PDF-writing library."""
    ops = ["BT", "/F1 10 Tf", "16 TL", "54 740 Td"]
    for line in lines:
        text = line.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
        ops.append(f"({text}) Tj T*")
    ops.append("ET")
    stream = "\n".join(ops).encode("latin-1")
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R"
        b" /Resources << /Font << /F1 5 0 R >> >> >>",
        b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n" + stream + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Courier /Encoding /WinAnsiEncoding >>",
    ]
    out = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    offsets = []
    for number, body in enumerate(objects, 1):
        offsets.append(len(out))
        out += str(number).encode() + b" 0 obj\n" + body + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n0 " + str(len(objects) + 1).encode() + b"\n0000000000 65535 f \n"
    for offset in offsets:
        out += f"{offset:010d} 00000 n \n".encode()
    out += (b"trailer\n<< /Size " + str(len(objects) + 1).encode() + b" /Root 1 0 R >>\nstartxref\n"
            + str(xref).encode() + b"\n%%EOF\n")
    return bytes(out)


def synthetic_lab_png() -> bytes:
    """The same synthetic report as a picture (the vision path of lab reading)."""
    from PIL import Image, ImageDraw, ImageFont

    try:
        font = ImageFont.load_default(size=26)
    except TypeError:  # an older Pillow: the small built-in bitmap font
        font = ImageFont.load_default()
    head = lab_report_lines()[:4]
    image = Image.new("RGB", (1200, 150 + 46 * (len(head) + len(LAB_ROWS) + 2)), "white")
    draw = ImageDraw.Draw(image)
    y = 40
    for line in head:
        draw.text((50, y), line, fill="black", font=font)
        y += 46
    y += 20
    columns = (50, 430, 600, 700, 960)
    for cells in (("Test", "Result", "Flag", "Reference range", "Unit"), *LAB_ROWS):
        for x, cell in zip(columns, cells):
            draw.text((x, y), cell, fill="black", font=font)
        y += 46
    draw.text((50, y + 20), "H = High   L = Low", fill="black", font=font)
    buf = io.BytesIO()
    image.save(buf, format="PNG")
    return buf.getvalue()


def synthetic_dicom() -> bytes:
    """One invented chest radiograph (CR, 512 x 512, 16 bit): two lung fields, a
    midline, and one round bright spot low in the left of the picture."""
    import numpy as np
    from pydicom.dataset import Dataset, FileMetaDataset
    from pydicom.uid import ExplicitVRLittleEndian, generate_uid

    size = 512
    yy, xx = np.mgrid[0:size, 0:size].astype(np.float64)
    img = np.full((size, size), 200.0)
    chest = ((xx - 256) / 215) ** 2 + ((yy - 270) / 235) ** 2 < 1
    img[chest] = 2300.0
    for cx in (160, 352):
        lung = ((xx - cx) / 78) ** 2 + ((yy - 250) / 150) ** 2 < 1
        img[lung] = 900.0
    img[(np.abs(xx - 256) < 26) & chest] = 2900.0
    for rib in range(8):  # faint ribs
        band = np.abs(yy - (120 + rib * 38) - 0.08 * np.abs(xx - 256)) < 4
        img[band & chest] += 260.0
    spot = (xx - 150) ** 2 + (yy - 330) ** 2 < 22 ** 2
    img[spot] = 2700.0
    sop_class, sop_uid = "1.2.840.10008.5.1.4.1.1.1", generate_uid(prefix="2.25.9100.")
    ds = Dataset()
    ds.file_meta = FileMetaDataset()
    ds.file_meta.MediaStorageSOPClassUID = sop_class
    ds.file_meta.MediaStorageSOPInstanceUID = sop_uid
    ds.file_meta.TransferSyntaxUID = ExplicitVRLittleEndian
    ds.SOPClassUID, ds.SOPInstanceUID = sop_class, sop_uid
    ds.StudyInstanceUID = generate_uid(prefix="2.25.9200.")
    ds.SeriesInstanceUID = generate_uid(prefix="2.25.9300.")
    ds.Modality, ds.StudyDate, ds.SeriesDate = "CR", "20260910", "20260910"
    ds.BodyPartExamined, ds.ViewPosition = "CHEST", "PA"
    ds.StudyDescription = "Synthetic self-check chest radiograph"
    ds.SeriesDescription = "Synthetic self-check chest PA"
    ds.PatientName, ds.PatientID, ds.PatientBirthDate = "SYNTHETIC^SELFCHECK", "SYN-SELFCHECK", ""
    ds.InstitutionName = "BALM synthetic self-check"
    ds.SeriesNumber, ds.InstanceNumber = 1, 1
    ds.Rows, ds.Columns = size, size
    ds.PhotometricInterpretation, ds.SamplesPerPixel = "MONOCHROME2", 1
    ds.BitsAllocated, ds.BitsStored, ds.HighBit, ds.PixelRepresentation = 16, 16, 15, 0
    ds.WindowCenter, ds.WindowWidth = 1600, 3200
    ds.PixelSpacing = [0.7, 0.7]
    ds.PixelData = np.clip(img, 0, 4095).astype(np.uint16).tobytes()
    buf = io.BytesIO()
    ds.save_as(buf, enforce_file_format=True)
    return buf.getvalue()


REPORT_TEXT = (
    "SYNTHETIC SELF-CHECK REPORT (not a real report). Chest radiograph, PA view. "
    "There is a rounded opacity of about 3 cm in the lower zone of one lung. "
    "The other lung is clear. No pleural effusion. The heart size is normal. "
    "Impression: solitary rounded lung opacity; comparison with earlier pictures is advised."
)
SWARM_QUESTION = ("My fasting glucose and HbA1c were above the reference range on my latest blood test. "
                  "Is my glucose rising between the two results, and what should I ask my clinician?")
TEAM_QUESTION = "What does the evidence say about metformin for prediabetes and cardiovascular outcomes?"
LIBRARY_QUERY = "metformin prediabetes cardiovascular outcomes"
TRIAL = {
    "nct_id": "NCT00000000",
    "title": "Synthetic self-check study of a structured exercise programme in adults with prediabetes",
    "status": "RECRUITING", "phase": "PHASE2", "study_type": "INTERVENTIONAL", "purpose": "PREVENTION",
    "conditions": "Prediabetes", "interventions": "Behavioral: structured exercise programme",
    "sponsor": "Synthetic Self-Check Sponsor", "enrollment": 120,
    "start_date": "2026-01", "completion_date": "2027-06",
}


# ================================================================= instance
@dataclass
class Reply:
    status: int
    data: object = None
    code: str = ""
    message: str = ""
    text: str = ""

    @property
    def ok(self) -> bool:
        return 200 <= self.status < 300


class Seat:
    """One signed-in synthetic account of the temporary instance."""

    def __init__(self, client, settings, user_id: str, sid: str, csrf: str):
        from balm.core.security import cookie_name_for

        self._client = client
        self.user_id = user_id
        self._headers = {"Cookie": f"{cookie_name_for(settings)}={sid}", "X-BALM-CSRF": csrf,
                         "Origin": settings.public_origin}

    def _reply(self, response) -> Reply:
        reply = Reply(response.status_code, text=response.text)
        try:
            body = response.json()
        except ValueError:
            return reply
        if isinstance(body, dict) and body.get("ok") is True:
            reply.data = body.get("data")
        elif isinstance(body, dict) and isinstance(body.get("error"), dict):
            reply.code = str(body["error"].get("code") or "")
            reply.message = str(body["error"].get("message") or "")
        return reply

    def get(self, path: str, **params) -> Reply:
        return self._reply(self._client.get(path, params=params or None, headers=self._headers))

    def post(self, path: str, body: dict | None = None) -> Reply:
        return self._reply(self._client.post(path, json=body if body is not None else {}, headers=self._headers))

    def upload(self, path: str, field_name: str, name: str, data: bytes, mime: str) -> Reply:
        return self._reply(self._client.post(path, files=[(field_name, (name, data, mime))],
                                             headers=self._headers))


class Unusable(Exception):
    """A feature did not give a usable result. `code` and `message` are the
    application's own wherever it has them."""

    def __init__(self, code: str, message: str, detail: dict | None = None):
        super().__init__(code)
        self.code, self.message, self.detail = code, message, detail or {}


class SwitchedOff(Exception):
    """The feature is off on this server by design or not configured."""

    def __init__(self, message: str, detail: dict | None = None):
        super().__init__(message)
        self.message, self.detail = message, detail or {}


class Check:
    """The temporary instance, its two synthetic accounts and its synthetic records."""

    def __init__(self, settings, tmp: Path, *, max_inflight: int = MAX_INFLIGHT,
                 job_timeout: float = JOB_TIMEOUT_S, swarm_timeout: float = SWARM_TIMEOUT_S,
                 say: Callable[[str], None] = lambda _line: None):
        self.settings, self.tmp, self.say = settings, tmp, say
        self.job_timeout, self.swarm_timeout = job_timeout, swarm_timeout
        self.max_inflight = max_inflight
        self.shared: dict = {}       # what one feature leaves for another
        self._memo: dict = {}
        self.client = None
        self.recorder: Recorder | None = None
        self.member: Seat | None = None
        self.admin: Seat | None = None

    # ------------------------------------------------------------ lifecycle
    def start(self) -> None:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")  # the test client's own deprecation notice
            from starlette.testclient import TestClient
        from balm.core import ai as ai_mod
        from balm.core.web import create_app

        app = create_app(self.settings)  # all enabled lanes, exactly as the portal builds it
        self.recorder = Recorder(ai_mod, self.settings, self.max_inflight)
        self.recorder.install()
        self.client = TestClient(app, base_url=self.settings.public_origin, raise_server_exceptions=False)
        self.client.__enter__()  # lifespan: migrations, lane start-up hooks, job workers
        self.member = self._account("member", "Synthetic Selfcheck Person")
        self.admin = self._account("admin", "Synthetic Selfcheck Operator")

    def _account(self, role: str, name: str) -> Seat:
        """An account made with the application's own functions (the same steps
        the invite flow ends in), with every consent allowed and a session."""
        from balm.core import auth, consent, db, sessions

        email = f"selfcheck-{role}-{secrets.token_hex(4)}@example.test"
        user = auth._create_user(email, role, name, secrets.token_urlsafe(24))
        con = db.get_db()
        with db.tx(con):
            con.execute("UPDATE users SET totp_enrolled=1 WHERE id=?", (user["id"],))
        for scope in consent.SCOPES:
            consent.set_consent(user["id"], scope, True, actor_id=user["id"])
        session = sessions.create(user["id"], idle_s=self.settings.session_idle_s,
                                  abs_s=self.settings.session_abs_s)
        return Seat(self.client, self.settings, user["id"], session["id"], session["csrf"])

    def stop(self) -> bool:
        """Stop the instance. False when a job worker is still alive: a model
        call in flight keeps its worker until it returns or the process exits."""
        from balm.core import jobs

        if self.client is not None:
            try:
                self.client.__exit__(None, None, None)
            except BaseException:  # noqa: BLE001 — jobs.stop() refuses while a worker is busy
                pass
        idle = jobs.operational_snapshot()["live_workers"] == 0
        if idle:
            try:
                from balm.core import db
                db.close_all()
            except BaseException:  # noqa: BLE001
                idle = False
        if self.recorder is not None:
            self.recorder.remove()
        return idle

    # --------------------------------------------------------------- helpers
    def need(self, reply: Reply, what: str = "") -> Reply:
        """A reply of the feature itself: an error is the feature's own failure."""
        if not reply.ok:
            raise Unusable(reply.code or f"http_{reply.status}",
                           reply.message or f"unexpected answer{' from ' + what if what else ''}")
        return reply

    def setup(self, reply: Reply, what: str) -> Reply:
        """A reply of a preparation step that calls no model (loading a record)."""
        if not reply.ok:
            raise Unusable("setup_failed", f"could not {what}: {reply.code or reply.status} {reply.message}".strip())
        return reply

    def wait(self, poll: Callable[[], dict], finished: Callable[[dict], bool], *, what: str,
             timeout: float) -> dict:
        t0 = time.monotonic()
        beat = t0
        while True:
            state = poll()
            if finished(state):
                return state
            now = time.monotonic()
            if now - t0 > timeout:
                raise Unusable("selfcheck_timeout", f"{what} did not finish within {int(timeout)} s")
            if now - beat >= 60:
                beat = now
                done = len(self.recorder.calls) if self.recorder else 0
                self.say(f"    … {what} still running ({int(now - t0)} s, {done} calls so far)")
            time.sleep(0.25 if now - t0 < 5 else 1.0)

    def wait_job(self, path: str, *, what: str, timeout: float | None = None) -> dict:
        """Poll a lane's own job route until the job is done or failed."""
        def poll() -> dict:
            reply = self.member.get(path)
            if not reply.ok or not isinstance(reply.data, dict):
                raise Unusable(reply.code or f"http_{reply.status}", reply.message or "job status unavailable")
            return reply.data
        job = self.wait(poll, lambda j: j.get("status") in ("done", "failed"), what=what,
                        timeout=timeout or self.job_timeout)
        if job.get("status") == "failed":
            code, message = job_error(job.get("error"))
            raise Unusable(code, message, {"job_error": str(job.get("error") or "")[:200]})
        return job

    def once(self, key: str, make: Callable[[], object]):
        if key not in self._memo:
            self._memo[key] = make()
        return self._memo[key]

    # ------------------------------------------------------- synthetic records
    def records(self) -> dict:
        """A visit, a medicine and a problem (no model involved)."""
        def make() -> dict:
            m = self.member
            visit = self.setup(m.post("/api/visit/visits", {
                "visit_date": "2026-09-14", "facility": "Synthetic Self-Check Clinic",
                "provider": "Synthetic Clinician",
                "reason": "Synthetic visit: cough for three weeks and a raised fasting glucose",
                "summary": "Synthetic self-check record. Chest radiograph requested. Fasting glucose "
                           "above range on two tests; diet and exercise advice given."}), "add the synthetic visit")
            med = self.setup(m.post("/api/meds/meds", {
                "name": "Metformin", "dose": "500 mg", "route": "oral",
                "schedule": "1 tablet with the evening meal", "start_day": "2026-09-15",
                "notes": "synthetic self-check record"}), "add the synthetic medicine")
            problem = self.setup(m.post("/api/records/items", {
                "kind": "problem", "display": "Prediabetes (synthetic self-check record)",
                "status": "active", "effective_dt": "2026-09-14", "source": "manual"}),
                "add the synthetic problem")
            return {"visit": visit.data["visit"]["id"], "med": med.data["med"]["id"],
                    "problem": problem.data["item"]["id"]}
        return self.once("records", make)

    def lab_values(self) -> dict:
        """Two sets of synthetic lab values entered by hand (a trend of two)."""
        def make() -> dict:
            m = self.member
            report = None
            for day, glucose, a1c in (("2026-06-02", "104", "5.8"), (LAB_COLLECTED, "112", "6.1")):
                report = self.setup(m.post("/api/labs/manual", {
                    "collected_at": day, "panel": "Metabolic Panel",
                    "rows": [{"name": "Glucose", "value": glucose, "unit": "mg/dL", "range": "70-99"},
                             {"name": "Hemoglobin A1c", "value": a1c, "unit": "%", "range": "4.0-5.6"}]}),
                    "enter the synthetic lab values").data["report_id"]
            facts = self.setup(m.get(f"/api/labs/reports/{report}"), "read the synthetic lab values").data["facts"]
            glucose_fact = next(f for f in facts if f.get("name") == "Glucose")
            events = self.setup(m.get("/api/swarm/records"), "list the synthetic records").data["events"]
            event = next(e for e in events if e.get("ref_type") == "labs_report" and e.get("ref_id") == report)
            return {"report_id": report, "fact_id": glucose_fact["fact_id"], "group": glucose_fact["group"],
                    "event_id": str(event["id"])}
        return self.once("lab_values", make)

    def study(self) -> str:
        """The synthetic DICOM picture, uploaded and indexed (no model involved)."""
        def make() -> str:
            m = self.member
            up = self.setup(m.upload("/api/imaging/upload", "file", "selfcheck-chest.dcm", synthetic_dicom(),
                                     "application/dicom"), "upload the synthetic DICOM picture").data
            if not up.get("job_id"):
                raise Unusable("setup_failed", "the synthetic DICOM picture was not accepted")
            job = self.wait_job(f"/api/imaging/jobs/{up['job_id']}", what="indexing the synthetic picture",
                                timeout=180)
            studies = (job.get("result") or {}).get("studies") or []
            if not studies:
                raise Unusable("setup_failed", "the synthetic DICOM picture could not be indexed")
            return studies[0]["study_id"]
        return self.once("study", make)


def job_error(error) -> tuple[str, str]:
    """A failed job's stored error ('AITimeout: …') as the application's own
    code and plain message."""
    from balm.core import ai as ai_mod

    name = str(error or "").split(":", 1)[0].strip()
    cls = getattr(ai_mod, name, None)
    if isinstance(cls, type) and issubclass(cls, ai_mod.AIUnavailable):
        code = getattr(cls, "code", "ai_unavailable")
        return code, ai_mod.ERROR_MESSAGES.get(code, ai_mod.ERROR_MESSAGES["ai_unavailable"])
    if name == "ConsentRequired":
        return "consent_required", "a consent the job needs is not allowed"
    return "job_failed", f"the background job stopped ({name or 'no reason stored'})"


# ================================================================= features
@dataclass(frozen=True)
class Feature:
    id: str
    title: str
    caller: str                    # the file under balm/ that calls the model or the service
    services: tuple[str, ...]      # what must have been reached: gate, literature, speech
    run: Callable[[Check], dict]
    needs: tuple[str, ...] = ()    # features that run first: this one builds on what they leave
    uses: str = ""                 # the thing it builds on (a key of Check.shared)
    slow: bool = False


FEATURES: list[Feature] = []


def feature(fid: str, title: str, caller: str, services: tuple[str, ...], *, needs: tuple[str, ...] = (),
            uses: str = "", slow: bool = False):
    def register(fn):
        FEATURES.append(Feature(fid, title, caller, services, fn, needs, uses, slow))
        return fn
    return register


@feature("health", "Admin health: gate and literature service answer", "balm/core/admin.py",
         ("gate", "literature"))
def f_health(c: Check) -> dict:
    health = c.need(c.admin.get("/api/admin/health")).data["health"]
    states = {name: health.get(name) for name in ("gate", "litsearch")}
    bad = {k: v for k, v in states.items() if v != "ok"}
    if bad:
        name, state = next(iter(bad.items()))
        raise Unusable(f"{name}_{state}", "; ".join(f"{k}: {v}" for k, v in states.items()), states)
    return states


def _lab_intake(c: Check, job_id: str, what: str, mark: int) -> dict:
    """The outcome of one labs.intake job, read from the lane's own job route.
    The job never fails on a model problem: it stores the report as "degraded"
    (PDF) or "needs_review" (picture). Either is a failed AI feature here.
    `mark` is the recorder position from before the file was handed over."""
    result = c.wait_job(f"/api/labs/jobs/{job_id}", what=what).get("result") or {}
    status, facts = result.get("status"), int(result.get("facts") or 0)
    detail = {"status": status, "results_read": facts, "to_check": result.get("needs_confirm")}
    calls = [k for k in c.recorder.since(mark) if k.service == "gate"]
    answered = bool(calls) and all(k.ok for k in calls)
    if result.get("degraded") or status == "degraded":
        why = ("the model answered, but its reply could not be read as result rows" if answered
               else "the model's double-check of the report did not answer")
        raise Unusable(str(result.get("error") or "degraded_voter"),
                       f"{why}; the report was stored as \"{status}\"", detail)
    if status != "done" or facts < 1:
        raise Unusable(str(result.get("error") or "unusable_reply"),
                       f"the report was not read (status {status}, {facts} results)", detail)
    return detail


@feature("labs.read_pdf", "Lab report reading, PDF (model double-check)",
         "balm/lanes/labs/engine/modelvoter.py (chat_rows, via pipeline.intake_job)", ("gate",))
def f_labs_pdf(c: Check) -> dict:
    mark = c.recorder.mark()
    out = c.need(c.member.upload("/api/labs/upload", "files", "selfcheck-labs.pdf",
                                 synthetic_pdf(lab_report_lines()), "application/pdf")).data[0]
    if not out.get("job_id"):
        raise Unusable(str(out.get("error") or "upload_refused"), "the synthetic lab PDF was not accepted")
    return _lab_intake(c, out["job_id"], "reading the lab PDF", mark)


@feature("labs.read_image", "Lab report reading, picture (two vision reads)",
         "balm/lanes/labs/engine/modelvoter.py (vision_rows, via pipeline.intake_job)", ("gate",))
def f_labs_image(c: Check) -> dict:
    mark = c.recorder.mark()
    out = c.need(c.member.upload("/api/labs/upload", "files", "selfcheck-labs.png",
                                 synthetic_lab_png(), "image/png")).data[0]
    if not out.get("job_id"):
        raise Unusable(str(out.get("error") or "upload_refused"), "the synthetic lab picture was not accepted")
    return _lab_intake(c, out["job_id"], "reading the lab picture", mark)


def _atlas_data(reply: Reply) -> dict:
    if not isinstance(reply.data, dict):
        raise Unusable("unusable_reply", "unexpected Atlas response format")
    return reply.data


def _atlas_note(c: Check, title: str, note: str) -> dict:
    assert c.member is not None
    base = "/api/records/atlas"
    rev = _atlas_data(c.setup(c.member.get(base), "open synthetic workspace"))["rev"]
    return _atlas_data(c.setup(c.member.post(base, {"op": "new", "rev": rev, "patch": {"title": title, "note": note}}),
                   "add a synthetic note"))


@feature("records.atlas", "Atlas: explicit filing suggestion", "balm/lanes/records/atlas.py", ("gate",))
def f_atlas(c: Check) -> dict:
    assert c.member is not None
    item = _atlas_note(c, "Radiology: MRI report", "Diagnostic imaging report of a ankle MRI.")
    reply = _atlas_data(c.need(c.member.post("/api/records/atlas/suggest", {"id": item["id"], "rev": item["rev"]})))
    if not reply.get("ai_draft") or reply.get("category") != "Imaging":
        raise Unusable("unusable_reply", "synthetic MRI report was not filed as Imaging")
    return {"category": "Imaging"}


@feature("records.semantic", "Atlas: index, verify, embed and rerank", "balm/lanes/records/semantic.py", ("gate",))
def f_semantic(c: Check) -> dict:
    assert c.member is not None
    # Bound the request to these two notes even when other checks have run.
    question = "An electrocardiogram recorded the electrical rhythm of the heart during a clinic visit."
    target = _atlas_note(c, "Cardiology", question)
    other = _atlas_note(c, "Billing", "The insurer sent an explanation of benefits with a copayment.")
    url = "/api/records/atlas/semantic"
    scope = {"ids": [other["id"], target["id"]], "rev": other["rev"]}
    indexed = _atlas_data(c.need(c.member.post(url, dict(scope, op="index"))))
    if indexed.get("indexed") != 2 or indexed.get("pending") != 0:
        raise Unusable("index_unavailable", "synthetic index was not built and verified")
    answer = _atlas_data(c.need(c.member.post(url, dict(scope, op="search", q=question))))
    hits = answer.get("hits") or []
    if answer.get("mode") != "reranked" or not hits or hits[0]["id"] != target["id"]:
        raise Unusable("retrieval_unavailable", "expected a reranked first-place synthetic document")
    return {"indexed": 2, "top_match": True}


@feature("records.read_as_labs", "Records document read as a lab report",
         "balm/lanes/records/routes.py (request_ocr -> labs.intake job)", ("gate",))
def f_records_ocr(c: Check) -> dict:
    lines = lab_report_lines()
    lines[2] = "Collected: 09/09/2026"  # a different document from the Labs upload
    out = c.setup(c.member.upload("/api/records/documents", "file", "selfcheck-record.pdf",
                                  synthetic_pdf(lines), "application/pdf"), "store the synthetic document").data[0]
    if "document" not in out:
        raise Unusable("setup_failed", f"the synthetic document was not stored ({out.get('error')})")
    mark = c.recorder.mark()
    ocr = c.need(c.member.post(f"/api/records/documents/{out['document']['id']}/ocr")).data["ocr"]
    if ocr.get("status") != "requested":
        raise Unusable(str(ocr.get("status") or "unavailable"), str(ocr.get("reason") or "not requested"))
    return _lab_intake(c, ocr["job_id"], "reading the Records document", mark)


RECORD_NOTE = (
    "Synthetic Self-Check Clinic\nOffice Visit Note\n\nDate of Service: 09/14/2026\n"
    "Provider: Synthetic Clinician\n\nHistory of Present Illness:\n"
    "Seen today for a sore right knee after a fall while hiking. She takes ibuprofen 400 mg when the knee "
    "hurts and has done so for a week. An X-ray of the knee taken today showed no fracture.\n"
)


def _record_read(c: Check, name: str, data: bytes, mime: str, body: dict, what: str) -> dict:
    """Store one synthetic document in Records, ask for it to be read, and
    return the finished reading job's result."""
    out = c.setup(c.member.upload("/api/records/documents", "file", name, data, mime),
                  "store the synthetic document").data[0]
    if "document" not in out:
        raise Unusable("setup_failed", f"the synthetic document was not stored ({out.get('error')})")
    asked = c.need(c.member.post(f"/api/records/documents/{out['document']['id']}/read", body)).data
    if not asked.get("job_id"):
        raise Unusable("not_read", "the synthetic document was not accepted for reading")
    return c.wait_job(f"/api/records/jobs/{asked['job_id']}", what=what).get("result") or {}


@feature("records.read_document", "Records document read into entries to check (model, quote guard)",
         "balm/lanes/records/reader.py (read_job: the chat model proposes entries)", ("gate",))
def f_records_read(c: Check) -> dict:
    result = _record_read(c, "selfcheck-visit-note.txt", RECORD_NOTE.encode("utf-8"), "text/plain", {},
                          "reading the Records document")
    model = result.get("model") or {}
    detail = {"status": result.get("status"), "kind": result.get("doc_class"),
              "to_check": result.get("proposals"), "model": model.get("status"),
              "model_entries": model.get("entries"), "dropped_by_quote_guard": model.get("dropped")}
    if result.get("status") != "read" or model.get("status") != "ok":
        raise Unusable(str(model.get("code") or model.get("status") or "unusable_reply"),
                       "the model's reading of the document could not be used "
                       f"(document: {result.get('status')}, model: {model.get('status')})", detail)
    if not model.get("entries"):
        raise Unusable("no_entries", "the model answered, but none of its entries quoted the document", detail)
    return detail


@feature("records.read_picture", "Records picture read by the vision model (on request)",
         "balm/lanes/records/reader.py (read_job: the vision model reads a picture page)", ("gate",))
def f_records_picture(c: Check) -> dict:
    result = _record_read(c, "selfcheck-record.png", synthetic_lab_png(), "image/png", {"pictures": "model"},
                          "reading the Records picture")
    detail = {"status": result.get("status"), "read_by": result.get("methods"), "characters": result.get("chars")}
    if result.get("status") != "read" or "vision" not in (result.get("methods") or []) \
            or int(result.get("chars") or 0) < 20:
        raise Unusable("unusable_reply", "the vision model returned no usable text for the picture", detail)
    return detail


@feature("labs.explain", "Explain this lab result (model + literature)",
         "balm/lanes/labs/engine/explain.py", ("gate", "literature"))
def f_labs_explain(c: Check) -> dict:
    data = c.need(c.member.post("/api/labs/explain", {"fact_id": c.lab_values()["fact_id"]})).data
    text, cites = str(data.get("text") or "").strip(), data.get("citations") or []
    if not text:
        raise Unusable("unusable_reply", "the explanation came back empty")
    if not cites:
        raise Unusable("no_literature_hits", "the literature search returned no papers for the explanation",
                       {"chars": len(text)})
    return {"chars": len(text), "citations": len(cites)}


@feature("insights.explain", "Insights: explain this trend", "balm/lanes/insights/routes.py", ("gate",))
def f_insights(c: Check) -> dict:
    data = c.need(c.member.post("/api/insights/explain", {"group": c.lab_values()["group"]})).data
    saved = data.get("explain") or {}
    text = str(saved.get("text") or saved.get("body") or "").strip()
    if not text:
        raise Unusable("unusable_reply", "the trend explanation came back empty")
    return {"chars": len(text), "points": len(data.get("series") or [])}


def _interview_step(data: dict, which: str) -> str:
    if data.get("done") and data.get("finish_reason") == "model_complete":
        return "model said the intake is complete"
    question = data.get("question") or {}
    if data.get("source") != "ai" or not question:
        raise Unusable(str(data.get("degraded_reason") or data.get("finish_reason") or "static_fallback"),
                       f"the {which} question came from the built-in list, not from the model "
                       f"(reason: {data.get('degraded_reason') or data.get('finish_reason')})")
    return "model question"


@feature("interview", "Intake interview: first and next question", "balm/lanes/interview/routes.py", ("gate",))
def f_interview(c: Check) -> dict:
    first = c.need(c.member.post("/api/interview/sessions", {
        "topic": "Synthetic self-check: cough for three weeks and a raised fasting glucose", "max_turns": 3})).data
    steps = [_interview_step(first, "first")]
    if not first.get("done"):
        nxt = c.need(c.member.post(f"/api/interview/sessions/{first['session']['id']}/turn", {
            "answer": "Synthetic answer: the cough started three weeks ago, it is dry and worse at night."})).data
        steps.append(_interview_step(nxt, "second"))
    return {"steps": steps}


@feature("trials.gist", "Trials: plain-language gist of a study", "balm/lanes/trials/routes.py", ("gate",))
def f_trials(c: Check) -> dict:
    c.setup(c.admin.post("/api/trials/catalog", {"source": "ai-selfcheck synthetic row", "trials": [TRIAL]}),
            "load the synthetic trial")
    data = c.need(c.member.post("/api/trials/gist", {"nct_id": TRIAL["nct_id"]})).data
    text = str(data.get("gist") or "").strip()
    if not text:
        raise Unusable("unusable_reply", "the gist came back empty")
    return {"chars": len(text)}


@feature("genomics.explain", "Genomics: explain a finding (model + literature)",
         "balm/lanes/genomics/routes.py", ("gate", "literature"))
def f_genomics(c: Check) -> dict:
    reply = c.member.post("/api/genomics/explain", {"gene": "CYP2C19"})
    if reply.status == 503 and reply.code == "feature_unavailable":
        raise SwitchedOff("switched off on this server by the application (feature_unavailable: "
                          "Genomics AI workflows are coming soon)")
    data = c.need(reply).data
    if data.get("degraded"):
        raise Unusable("degraded", str(data.get("message") or "AI assistance is unavailable right now"))
    text = str(data.get("explanation") or "").strip()
    if not text:
        raise Unusable("unusable_reply", "the explanation came back empty")
    if data.get("degraded_lit") or not data.get("citations"):
        raise Unusable("degraded_lit", "the explanation came back without literature: the search "
                       + ("failed" if data.get("degraded_lit") else "returned no papers"), {"chars": len(text)})
    return {"chars": len(text), "citations": len(data["citations"])}


def imaging_draft_problem(draft: dict) -> tuple[dict, str, str]:
    """A stored AI image-read draft -> (facts, code, message); code "" when the
    read is complete. Reads the two-reads-per-series draft (ERRATA E18) and the
    threaded draft (ERRATA E19: turns, a pictures-only verdict, then the record)
    alike, by the fields each carries."""
    cover, history = draft.get("coverage") or {}, draft.get("history") or {}
    turns = [t for t in draft.get("turns") or [] if isinstance(t, dict)]
    verdict = draft.get("pictures_only") if isinstance(draft.get("pictures_only"), dict) else {}
    record = draft.get("reconciliation") if isinstance(draft.get("reconciliation"), dict) else {}
    cost = draft.get("cost") if isinstance(draft.get("cost"), dict) else {}
    facts = {"draft_version": draft.get("version"), "findings": len(draft.get("findings") or []),
             "series_read": cover.get("series_read"), "series_total": cover.get("series_total"),
             "pictures_read": cover.get("pictures_read"), "history_attached": bool(history.get("attached"))}
    if turns:
        facts["turns_answered"] = sum(1 for t in turns if t.get("status") == "answered")
        facts["turns"] = len(turns)
    if record:
        facts["record_comparison"] = record.get("status")
    if "series_compared" in cover:
        facts["series_compared"] = cover.get("series_compared")
    reasons = [str(x.get("reason")) for x in [verdict, *turns, *(draft.get("series") or [])]
               if isinstance(x, dict) and x.get("reason")]
    why = "; ".join(dict.fromkeys(reasons))
    if draft.get("status") != "ok" or not cover.get("series_read"):
        return facts, "unusable_reply", why or "the AI did not give a readable answer from the pictures"
    if any(t.get("status") != "answered" for t in turns) or cost.get("calls_failed"):
        return facts, "unusable_reply", why or "a turn of the read failed"
    if "series_compared" in cover and cover.get("series_read") != cover.get("series_total"):
        return facts, "unusable_reply", why or "not every series was read"
    if not history.get("attached"):
        return facts, "history_not_attached", ("the person's record was not brought into the read ("
                                               f"{history.get('why_not') or 'no reason given'})")
    if "series_compared" in cover and cover.get("series_compared") != cover.get("series_read"):
        return facts, "unusable_reply", why or "the read with the record attached did not finish"
    if record and record.get("status") != "ok":
        return facts, "unusable_reply", str(record.get("reason") or "the comparison with the record failed")
    return facts, "", ""


@feature("imaging.read", "Imaging AI read (the connected read: from the pictures, then with the record)",
         "balm/lanes/imaging/jobs.py (ai_read_job; its model calls are made in "
         "balm/lanes/imaging/engine/threaded.py)", ("gate",))
def f_imaging_read(c: Check) -> dict:
    c.records()  # the part of the read that uses the person's record needs one
    study = c.study()
    job_id = c.need(c.member.post(f"/api/imaging/studies/{study}/ai-read")).data["job_id"]
    result = c.wait_job(f"/api/imaging/jobs/{job_id}", what="the imaging AI read").get("result") or {}
    detail = c.need(c.member.get(f"/api/imaging/studies/{study}")).data
    saved = next((d for d in detail.get("ai_drafts") or [] if d.get("id") == result.get("draft_id")), None)
    if saved is None:
        raise Unusable("unusable_reply", "the read finished but no draft was stored")
    c.shared["imaging.study"] = study  # a draft exists: the report check can run even if this read is partial
    facts, code, message = imaging_draft_problem(saved.get("draft") or {})
    if code:
        raise Unusable(code, message, facts)
    return facts


@feature("imaging.report_check", "Imaging report check (concordance)", "balm/lanes/imaging/routes.py",
         ("gate",), needs=("imaging.read",), uses="imaging.study")
def f_imaging_report(c: Check) -> dict:
    study = c.shared["imaging.study"]
    data = c.need(c.member.post(f"/api/imaging/studies/{study}/concordance", {"report_text": REPORT_TEXT})).data
    counts = {k: len(data.get(k) or []) for k in ("agreements", "disagreements", "missed")}
    if data.get("status") != "ok":
        raise Unusable(str(data.get("status") or "unusable_reply"),
                       "the model's comparison could not be read as the asked-for list", counts)
    return counts


@feature("library.search", "Library: search the literature", "balm/lanes/library/lit.py (LitSearch.search)",
         ("literature",))
def f_library_search(c: Check) -> dict:
    data = c.need(c.member.post("/api/library/search", {"query": LIBRARY_QUERY, "k": 5})).data
    hits = [h for h in data.get("hits") or [] if h.get("doc_id")]
    if not hits:
        raise Unusable("no_literature_hits", "the search returned no papers")
    c.shared["library.hit"] = hits[0]
    return {"hits": len(hits)}


@feature("library.doc", "Library: open one paper", "balm/lanes/library/lit.py (LitSearch.doc)",
         ("literature",), needs=("library.search",), uses="library.hit")
def f_library_doc(c: Check) -> dict:
    doc = c.need(c.member.get(f"/api/library/doc/{c.shared['library.hit']['doc_id']}")).data["doc"]
    if not str(doc.get("title") or "").strip():
        raise Unusable("unusable_reply", "the paper came back without a title")
    return {"abstract_chars": len(doc.get("abstract") or "")}


@feature("library.similar", "Library: similar papers", "balm/lanes/library/lit.py (LitSearch.similar)",
         ("literature",), needs=("library.search",), uses="library.hit")
def f_library_similar(c: Check) -> dict:
    data = c.need(c.member.post("/api/library/similar", {"doc_id": c.shared["library.hit"]["doc_id"], "k": 5})).data
    if not data.get("hits"):
        raise Unusable("no_literature_hits", "no similar papers came back")
    return {"hits": len(data["hits"])}


@feature("library.cite", "Library: cite a paper", "balm/lanes/library/lit.py (LitSearch.cite)",
         ("literature",), needs=("library.search",), uses="library.hit")
def f_library_cite(c: Check) -> dict:
    data = c.need(c.member.get(f"/api/library/cite/{c.shared['library.hit']['doc_id']}", format="bibtex")).data
    if not str(data.get("citation") or "").strip():
        raise Unusable("unusable_reply", "the citation came back empty")
    return {"chars": len(data["citation"])}


@feature("library.stats", "Library: size of the paper index", "balm/lanes/library/routes.py (corpus_count)",
         ("literature",))
def f_library_stats(c: Check) -> dict:
    data = c.need(c.member.get("/api/library/stats")).data
    corpus = data.get("corpus") or {}
    if data.get("degraded") or corpus.get("documents") is None:
        raise Unusable("degraded", "the size of the paper index could not be fetched", {"corpus": corpus})
    return {"documents": corpus["documents"]}


@feature("library.export", "Library: export saved papers with citations",
         "balm/lanes/library/routes.py (export -> LitSearch.cite)", ("literature",),
         needs=("library.search",), uses="library.hit")
def f_library_export(c: Check) -> dict:
    hit = c.shared["library.hit"]
    c.setup(c.member.post("/api/library/items", {"doc_id": hit["doc_id"], "title": hit.get("title") or "",
                                                  "journal": hit.get("journal") or "", "year": hit.get("year")}),
            "save the paper to the synthetic shelf")
    reply = c.member.get("/api/library/export", format="bibtex")
    if not reply.ok:
        raise Unusable(reply.code or f"http_{reply.status}", reply.message or "the export failed")
    if "% degraded:" in reply.text:
        raise Unusable("degraded", "the citation was built locally: the literature service did not supply it")
    return {"chars": len(reply.text)}


@feature("lit_team", "Literature team (search, seven model turns, a finished answer)",
         "balm/lanes/litteam/engine.py (via balm/core/lit_team.py)", ("gate", "literature"))
def f_lit_team(c: Check) -> dict:
    run = c.need(c.member.post("/api/lit/team-chat", {"question": TEAM_QUESTION})).data
    path = f"/api/lit/team-chat/{run['id']}"

    def poll() -> dict:
        return c.need(c.member.get(path)).data
    run = c.wait(poll, lambda r: r.get("status") in ("complete", "no_consensus", "draft"),
                 what="the literature team", timeout=c.job_timeout)
    detail = {"status": run.get("status"), "turns": len(run.get("transcript") or []),
              "evidence": len(run.get("evidence") or [])}
    final = run.get("final") or {}
    if run.get("evidence"):  # a paper the team retrieved can be cited whatever became of its turns
        c.shared["lit_team.cite"] = (run["id"], run["evidence"][0]["id"])
    if run.get("status") == "draft" or not str(final.get("text") or "").strip():
        raise Unusable(str(run.get("reason") or "unusable_reply"),
                       str(run.get("reason_message") or "the team stopped without an answer"), detail)
    return detail


@feature("lit_team.cite", "Literature team: citation of a paper it used", "balm/core/lit_team.py (h_cite)",
         ("literature",), needs=("lit_team",), uses="lit_team.cite")
def f_lit_team_cite(c: Check) -> dict:
    run_id, ref = c.shared["lit_team.cite"]
    reply = c.member.get(f"/api/lit/team-chat/{run_id}/cite/{ref}")
    if not reply.ok or not reply.text.strip():
        raise Unusable(reply.code or f"http_{reply.status}", reply.message or "no citation came back")
    return {"chars": len(reply.text)}


@feature("swarm", "Swarm review: a full small run to a held result",
         "balm/lanes/swarm/engine/run.py", ("gate", "literature"), slow=True)
def f_swarm(c: Check) -> dict:
    from balm.lanes.swarm.engine import run as swarm_run

    labs = c.lab_values()
    created = c.need(c.member.post("/api/swarm/runs", {"question": SWARM_QUESTION,
                                                       "records": [labs["event_id"]]})).data
    path = f"/api/swarm/runs/{created['run_id']}"

    def poll() -> dict:
        return c.need(c.member.get(path)).data
    run = c.wait(poll, lambda r: r.get("status") != "running", what="the swarm run", timeout=c.swarm_timeout)
    payload = run  # the stored payload is merged into the run
    roster = payload.get("roster") or []
    plan = payload.get("plan") or {}
    synthesis = payload.get("synthesis") or {}
    detail = {"status": run.get("status"), "seats": [s.get("role") for s in roster],
              "seats_failed": payload.get("seats_failed"), "claims": len(payload.get("claims") or []),
              "plan": plan.get("source"), "lit_query": payload.get("lit_query"),
              "lit_hits": len(payload.get("lit_hits") or []),
              "rounds": {r.get("id"): r.get("status") for r in payload.get("rounds") or []},
              "retries": sum(int(s.get("retries") or 0) for s in roster),
              # the deliberating swarm (ERRATA E26): rounds of deliberation that ran, rows of the table
              # of explanations, issues, claims checked against the records, independent write-ups
              "deliberation_rounds": (payload.get("deliberation") or {}).get("ran"),
              "explanations": len((payload.get("differential") or {}).get("rows") or []),
              "issues": len(payload.get("issues") or []),
              "claims_checked": sum(int(s.get("checked") or 0) for s in roster),
              "write_ups": (synthesis.get("agreement") or {}).get("runs"),
              # the comparison of the explanations two at a time (its judge is the text model), the
              # questions between seats, and the fingerprint of what the seats read
              "comparison": (payload.get("tournament") or {}).get("status"),
              "comparison_verdicts": (payload.get("tournament") or {}).get("verdicts"),
              "questions": len((payload.get("seat_questions") or {}).get("asked") or []),
              "reading": [str(x.get("sha256") or "")[:12] for x in (payload.get("reading") or {}).get("subsets") or []]}
    if run.get("status") != "held":
        error = str(run.get("error") or "run_failed")
        words = swarm_run.REFEREE_FAILURE_TEXT.get(error, error)
        raise Unusable(error if re.fullmatch(r"[a-z_]+", error) else "run_failed", f"the run ended "
                       f"{run.get('status')}: {words}", detail)
    seat_errors = [f"{s.get('role')}: {s.get('error_code')} ({s.get('error')})" for s in roster
                   if s.get("error_code")]
    if seat_errors:
        first = next(s for s in roster if s.get("error_code"))
        raise Unusable(str(first["error_code"]), "; ".join(seat_errors), detail)
    if plan.get("source") != "planner":
        raise Unusable(str(plan.get("error") or "planner_fell_back").split(":")[0],
                       f"the planner's model call gave no usable plan ({plan.get('error')}); the rules chose the team",
                       detail)
    follow_up = synthesis.get("follow_up") or {}
    if follow_up.get("error"):
        raise Unusable("follow_up_failed", str(follow_up["error"]), detail)
    if not str(synthesis.get("text") or "").strip():
        raise Unusable("unusable_reply", "the run is held but carries no synthesis", detail)
    if payload.get("lit_query") and not payload.get("lit_hits"):
        raise Unusable("no_literature_hits", "the literature scout's search returned no papers", detail)
    return detail


MEDS_PAIR = ("Warfarin", "Aspirin")  # two names every medical literature index has papers on


@feature("meds.interactions", "Medications: interaction check (lookups, the reasoning model, cited statements)",
         "balm/lanes/meds/interactions.py", ("gate", "literature"))
def f_meds_interactions(c: Check) -> dict:
    """Two synthetic medicines checked together through the lane's own job.
    With the web lookup set up on this server (BALM_WEBLOOKUP_*) the check
    runs the way a consenting person's does (name lookup, labels, web search,
    literature); without it, the local-only way. Either way the pair must end
    with at least one statement that cites a retrieved source."""
    m = c.member
    for name in MEDS_PAIR:
        c.setup(m.post("/api/meds/meds", {"name": name, "start_day": "2026-09-15",
                                          "notes": "synthetic self-check record"}), "add a synthetic medicine")
    state = c.need(m.get("/api/meds/interactions")).data
    web, library = state.get("web") or {}, state.get("library") or {}
    if not web.get("set_up") and not library.get("set_up"):
        raise SwitchedOff("not configured on this server (BALM_WEBLOOKUP_BASE and BALM_LIT_BASE are empty)")
    mode = "web" if web.get("set_up") and web.get("offered") and web.get("consent") else "local"
    started = c.need(m.post("/api/meds/interactions/check", {"mode": mode})).data

    def poll() -> dict:
        return c.need(m.get(f"/api/meds/interactions/jobs/{started['job_id']}")).data
    job = c.wait(poll, lambda j: j.get("status") in ("done", "failed"), what="the interaction check",
                 timeout=c.job_timeout)
    if job.get("status") == "failed":
        raise Unusable(str(job.get("error_code") or "job_failed"), str(job.get("error") or "the check failed"))
    last = c.need(m.get("/api/meds/interactions")).data.get("last") or {}
    wanted = [name.lower() for name in MEDS_PAIR]
    pair = next((p for p in last.get("pairs") or []
                 if all(name in str(p.get("label") or "").lower() for name in wanted)), None)
    lookups = last.get("lookups") or {}
    detail = {"mode": mode, "status": last.get("status"), "pairs": len(last.get("pairs") or []),
              "state": (pair or {}).get("state"), "statements": len((pair or {}).get("statements") or []),
              "sources": len((pair or {}).get("sources") or []), "web_lookups": lookups.get("web_ok", 0),
              "web_set_up": bool(web.get("set_up"))}
    if pair is None:
        raise Unusable("unusable_reply", "the check saved no result for the two synthetic medicines", detail)
    if last.get("problems"):
        raise Unusable("lookup_failed", " ".join(str(x) for x in last["problems"])[:300], detail)
    if mode == "web" and not lookups.get("web_ok"):
        raise Unusable("lookup_failed", "no web lookup answered", detail)
    if not pair.get("sources"):
        raise Unusable("no_literature_hits", "the lookups found nothing about two medicines every source "
                       "knows", detail)
    if pair.get("state") != "written":
        raise Unusable(str(pair.get("writeup") or "unusable_reply"),
                       "the model wrote no statement that cites a retrieved source", detail)
    return detail


ASK_QUESTION = "What dose of metformin is on my medicine list, and when was it started?"


@feature("helper.chat", "Chat helper: one turn with its tools (the round button on every page)",
         "balm/lanes/helper/engine.py (run_turn) balm/lanes/helper/routes.py (search_literature)", ("gate",))
def f_helper_chat(c: Check) -> dict:
    """One synthetic question through the helper's own route: the model must
    answer, in JSON, with a reply the person can read (a tool use first is fine)."""
    out = c.need(c.member.post("/api/helper/chat", {
        "messages": [{"role": "user", "content": "Synthetic self-check: how do I upload a lab report in BALM?"}],
        "page": {"path": "/home", "title": "Home"}})).data or {}
    detail = {"steps": len(out.get("steps") or []), "actions": len(out.get("actions") or []),
              "reply_chars": len(out.get("reply") or "")}
    if not (out.get("reply") or "").strip() or out.get("reply", "").startswith("I ran out of time"):
        raise Unusable("unusable_reply", "the helper gave no answer", detail)
    return detail


@feature("ask", "Ask: a question answered from the person's own records (one model call, then the guard)",
         "balm/lanes/ask/answer.py", ("gate",))
def f_ask(c: Check) -> dict:
    """One question about the synthetic medicine, through the lane's own route.
    Retrieval must find the record, the model must be called, and at least one
    sentence it writes must be carried by the record it cites (the guard keeps
    it); "Your records here do not say." is a failed feature here."""
    c.records()
    turn = c.need(c.member.post("/api/ask/questions", {"question": ASK_QUESTION})).data.get("turn") or {}
    used = turn.get("ai") or {}
    detail = {"outcome": turn.get("outcome"), "retrieved": turn.get("retrieved"),
              "sentences_kept": len(turn.get("sentences") or []),
              "sentences_dropped": (turn.get("dropped") or {}).get("count"),
              "records_cited": len(turn.get("sources") or []), "model_calls": used.get("calls")}
    if not turn.get("retrieved"):
        raise Unusable("setup_failed", "the search of the synthetic records found nothing to hand to the model", detail)
    if not used.get("used"):
        raise Unusable("unusable_reply", "no model call was made for the question", detail)
    if turn.get("outcome") != "answered" or not turn.get("sources"):
        raise Unusable("unusable_reply", "the model wrote no sentence that the record it cited carries", detail)
    return detail


@feature("ask.cortex", "Cortex: find evidence in a permitted card", "balm/lanes/ask/cortex.py", ("gate",))
def f_cortex(c: Check) -> dict:
    assert c.member is not None
    c.records()
    reply = _atlas_data(c.need(c.member.post("/api/ask/cortex", {"q": "Metformin", "card": "meds"})))
    found = reply.get("sources") or []
    if (reply.get("mode") != "hybrid" or not found or found[0]["card"] != "meds" or
            "metformin" not in found[0]["excerpt"].lower()):
        raise Unusable("cortex_unavailable", "No matching reranked medication source")
    return {"source": "meds", "mode": "hybrid"}


ONBOARD_ANSWERS = {  # invented answers (ERRATA E37)
    "conditions": "No diabetes, high blood pressure; Hand, foot and mouth disease",
    "medications": "Metformin 1,000 mg twice a day, Vitamin D 2,000 IU; allergic to penicillin",
    "history": "Knee surgery in 2019 and an MRI of my back",
}


@feature("onboard.read", "Getting started: the answers read into entries by the model (checked against the words)",
         "balm/core/onboard_read.py", ("gate",))
def f_onboard_read(c: Check) -> dict:
    """The set-up interview answered with invented words, then the review's
    entries: the model must have read every answer (none fell back to the
    rules), kept the dose with its medicine and "Hand, foot and mouth
    disease" whole, left "No diabetes" out and read penicillin as an allergy."""
    d = c.need(c.member.post("/api/onboard/turn", {"action": "start"})).data
    for _ in range(20):
        if d.get("done"):
            break
        q = d["question"]
        if q["id"] in ONBOARD_ANSWERS:
            body = {"session": d["session"], "text": ONBOARD_ANSWERS[q["id"]]}
        elif q.get("options") and not q.get("multi"):
            body = {"session": d["session"], "choice": q["options"][0]["value"]}
        else:
            body = {"session": d["session"], "action": "skip"}
        d = c.need(c.member.post("/api/onboard/turn", body)).data
    drafts = c.need(c.member.get("/api/onboard/progress")).data.get("drafts") or []
    texts = {(x.get("kind"), x.get("text")) for x in drafts}
    detail = {"entries": len(drafts), "read_by_model": sum(1 for x in drafts if x.get("read_by") == "model"),
              "read_by_rules": sum(1 for x in drafts if x.get("read_by") == "rules")}
    if not drafts:
        raise Unusable("setup_failed", "the interview gave no entries to keep", detail)
    if detail["read_by_rules"]:
        raise Unusable("unusable_reply", "the model's read was not used for every answer (the rules read some)", detail)
    want = {("medicine", "Metformin 1,000 mg twice a day"), ("problem", "Hand, foot and mouth disease"),
            ("allergy", "penicillin")}
    if not want <= texts or any("diabetes" in (t or "").lower() for _k, t in texts):
        raise Unusable("unusable_reply", "the entries are not the ones the invented answers name", detail)
    return detail


@feature("case.sheet_wording", "Cases: shorter wording for the doctor sheet (one model call, then the guard)",
         "balm/lanes/case/wording.py", ("gate",))
def f_case_wording(c: Check) -> dict:
    """A synthetic case that links the synthetic lab values. Its sheet is
    written without a model; then the one optional wording pass runs through
    the lane's own route. The model must answer in the form the sheet reads
    (a tagged line for each line it was sent). What it rewrote is kept only
    where the application's guard lets it, so "nothing shortened" is a usable
    result; an answer that cannot be read is a failed feature here."""
    m = c.member
    labs = c.lab_values()
    c.records()
    case = c.setup(m.post("/api/case/cases", {"title": "Synthetic self-check: is my fasting glucose rising?"}),
                   "open the synthetic case").data["case"]
    c.setup(m.post(f"/api/case/cases/{case['id']}/records", {"add": [f"labs:{labs['report_id']}"]}),
            "link the synthetic lab values to the case")
    sheet = c.setup(m.post(f"/api/case/cases/{case['id']}/sheet",
                           {"questions": ["Synthetic question: is my fasting glucose rising?"]}),
                    "write the synthetic sheet").data["sheet"]
    wording = c.need(m.post(f"/api/case/sheets/{sheet['id']}/tighten")).data.get("wording") or {}
    detail = {"status": wording.get("status"), "lines_sent": wording.get("lines"),
              "lines_answered": wording.get("answered"), "shortened": wording.get("tightened"),
              "refused_by_the_guard": wording.get("kept_original")}
    if wording.get("status") == "nothing_to_do":
        raise Unusable("setup_failed", "the synthetic sheet holds no line from a record to shorten", detail)
    if wording.get("status") not in ("tightened", "unchanged"):
        raise Unusable("unusable_reply", "the model's answer held no line in the form the sheet reads; "
                       "the sheet was left as it was", detail)
    return detail


@feature("speech", "Speech services (ASR, TTS): reachability only", "balm/core/onboard_voice.py",
         ("speech",))
def f_speech(c: Check) -> dict:
    data = c.need(c.member.get("/api/onboard/voice")).data
    states = {name: ("ok" if data[name]["available"] else str(data[name]["reason"])) for name in ("asr", "tts")}
    if all(state == "not_configured" for state in states.values()):
        raise SwitchedOff("not configured on this server (BALM_ASR_BASE and BALM_TTS_BASE are empty)", states)
    bad = {k: v for k, v in states.items() if v not in ("ok", "not_configured")}
    if bad:
        name, state = next(iter(bad.items()))
        raise Unusable(state, "; ".join(f"{k}: {v}" for k, v in states.items()), states)
    return states


# =================================================================== runner
@dataclass
class Result:
    feature: str
    title: str
    caller: str
    result: str
    reached: bool | None = None
    not_reached: list[str] = field(default_factory=list)
    answered: list[str] = field(default_factory=list)   # "alias > deployment" pairs that answered
    seconds: float = 0.0
    calls: int = 0
    tokens_in: int = 0
    tokens_out: int = 0
    usable: bool | None = None
    error_code: str = ""
    error_message: str = ""
    cause: str = ""            # what the last failing outbound call said, when there was one
    detail: dict = field(default_factory=dict)
    call_log: list[dict] = field(default_factory=list)

    def as_dict(self) -> dict:
        return dict(self.__dict__)


def select(only: list[str], skip_slow: bool) -> tuple[list[Feature], dict[str, str]]:
    """The features to run, in registry order, with what each needs; and the ones
    left out with the reason. Unknown names are refused."""
    by_id = {f.id: f for f in FEATURES}
    unknown = [name for name in only if name not in by_id]
    if unknown:
        raise Refused(f"unknown feature: {', '.join(unknown)} (see --list)")
    wanted = set(only) if only else set(by_id)
    left_out: dict[str, str] = {}
    if skip_slow:
        for f in FEATURES:
            if f.slow and f.id in wanted and f.id not in only:
                wanted.discard(f.id)
                left_out[f.id] = "left out by --skip-slow"
    grew = True
    while grew:  # what a chosen feature builds on runs too
        grew = False
        for fid in list(wanted):
            for need in by_id[fid].needs:
                if need not in wanted:
                    wanted.add(need)
                    grew = True
    return [f for f in FEATURES if f.id in wanted], left_out


def run_feature(c: Check, f: Feature) -> Result:
    res = Result(f.id, f.title, f.caller, FAIL)
    if f.uses and f.uses not in c.shared:
        # what it builds on was never produced: it cannot be proven either way
        res.usable, res.error_code = False, "blocked"
        res.error_message = f"needs {', '.join(f.needs)}, which did not give a usable result"
        return res
    mark = c.recorder.mark()
    t0 = time.monotonic()
    try:
        res.detail = f.run(c) or {}
        res.result, res.usable = OK, True
    except SwitchedOff as off:
        res.result, res.error_message, res.detail = OFF, off.message, off.detail
    except Unusable as bad:
        res.usable, res.error_code, res.error_message, res.detail = False, bad.code, bad.message, bad.detail
    except (KeyboardInterrupt, Interrupted):
        raise
    except Exception as exc:  # noqa: BLE001 — one feature's surprise must not end the run
        res.usable, res.error_code = False, "selfcheck_error"
        res.error_message = f"the self-check itself stopped on {type(exc).__name__}: {exc}"[:240]
    res.seconds = round(time.monotonic() - t0, 1)
    calls = c.recorder.since(mark)
    res.calls = len(calls)
    res.tokens_in = sum(k.tokens_in for k in calls)
    res.tokens_out = sum(k.tokens_out for k in calls)
    res.call_log = [k.as_dict() for k in calls]
    seen = []
    for k in calls:
        if k.service == "gate" and (k.op in ("chat", "embed") and k.model is not None or k.op == "rerank" and k.deployment):
            pair = f"{k.alias} > {k.deployment or 'deployment not reported'}"
            if pair not in seen:
                seen.append(pair)
    if not seen and any(k.service == "gate" and k.reached for k in calls):
        seen.append("gate")
    for service in ("literature", "speech"):
        if any(k.service == service and k.reached for k in calls):
            seen.append(f"{service} service")
    res.answered = seen
    if res.result != OFF:
        res.not_reached = [s for s in f.services if not any(k.service == s and k.reached for k in calls)]
        res.reached = not res.not_reached
        failing = [k for k in calls if k.problem]
        if res.result == FAIL and failing:
            res.cause = failing[-1].problem or ""
    return res


# =================================================================== output
def _table(rows: list[list[str]]) -> str:
    widths = [max(len(r[i]) for r in rows) for i in range(len(rows[0]))]
    lines = []
    for n, row in enumerate(rows):
        lines.append("  ".join(cell.ljust(widths[i]) for i, cell in enumerate(row)).rstrip())
        if n == 0:
            lines.append("  ".join("-" * w for w in widths))
    return "\n".join(lines)


def render_table(report: dict) -> str:
    rows = [["feature", "result", "reached", "alias > deployment", "seconds", "tokens in/out", "usable", "error"]]
    for r in report["features"]:
        if r["result"] in (OFF, SKIPPED):
            rows.append([r["feature"], r["result"], "-", "-", "-", "-", "-", r["error_message"]])
            continue
        reached = "-" if r["reached"] is None else "yes" if r["reached"] else (
            "no" + (f" ({', '.join(r['not_reached'])})" if r["not_reached"] else ""))
        error = ""
        if r["result"] == FAIL:
            error = f"{r['error_code']}: {r['error_message']}"
            if r["cause"]:
                error += f" [{r['cause']}]"
        rows.append([r["feature"], r["result"], reached, "; ".join(r["answered"]) or "-", f"{r['seconds']:.1f}",
                     f"{r['tokens_in']:,}/{r['tokens_out']:,}" if r["tokens_in"] or r["tokens_out"] else "-",
                     "yes" if r["usable"] else "no", error])
    counts = report["counts"]
    head = (f"BALM AI self-check — environment {report['environment']}, gate {report['gate'] or 'not set'}, "
            f"literature {report['literature'] or 'not set'}\n"
            f"chat alias {report['chat_alias']}, vision alias {report['vision_alias']}, reasoning alias "
            f"{report['reason_alias']}; deployment check {'ON' if report['deployment_check'] else 'off (not prod)'}\n")
    tail = (f"\n{counts[OK]} ok, {counts[FAIL]} failed, {counts[OFF]} off, {counts[SKIPPED]} skipped; "
            f"{report['seconds']:.0f} s; at most {report['peak_inflight']} call(s) in flight.\n"
            + ("RESULT: every feature that ran is usable." if report["ok"] else
               "RESULT: FAILED — at least one AI feature does not work on this server.")
            + (f"\nTemporary folder kept: {report['tmp_kept']}" if report.get("tmp_kept") else ""))
    # Review finding H2: an address reached unencrypted is said in words, pass or fail.
    tail += "".join(f"\nWARNING: {sentence}" for sentence in report.get("transport_warnings") or [])
    return head + "\n" + _table(rows) + "\n" + tail


def list_features() -> str:
    rows = [["feature", "calls the model / service in", "what it exercises"]]
    for f in FEATURES:
        rows.append([f.id + (" (slow)" if f.slow else ""), f.caller, f.title])
    return _table(rows)


class Redactor:
    """Last line of defence: the gate key never reaches the output."""

    def __init__(self, key_file: str = ""):
        self._secret = ""
        try:
            if key_file:
                self._secret = Path(key_file).read_text(encoding="utf-8").strip()
        except (OSError, UnicodeError):
            self._secret = ""

    def clean(self, text: str) -> str:
        if len(self._secret) >= 6:
            text = text.replace(self._secret, "[gate key removed]")
        return text


def key_file_state(settings) -> str:
    """Metadata only: is there a key file the service user can read?"""
    if not settings.ai_key_file:
        return "not set"
    path = Path(settings.ai_key_file)
    if not path.is_file():
        return "missing"
    if not os.access(path, os.R_OK):
        return "not readable by this user"
    return "readable" if path.stat().st_size else "empty"


# ===================================================================== main
def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="python -m deploy.ai_selfcheck",
                                description="Prove that every AI feature works on this server (synthetic data, "
                                            "temporary instance; the real data directory is never opened).")
    p.add_argument("--env-file", help="the env file the portal uses, e.g. /etc/balm/balm.env")
    p.add_argument("--only", action="append", default=[], metavar="FEATURE",
                   help="run one feature (repeat or separate with commas); what it builds on runs too")
    p.add_argument("--skip-slow", action="store_true", help="leave out the full swarm run")
    p.add_argument("--json", action="store_true", help="machine-readable output on stdout")
    p.add_argument("--keep", action="store_true", help="keep the temporary folder (for debugging)")
    p.add_argument("--list", action="store_true", help="list the features and exit")
    p.add_argument("--tmp-root", help="parent of the temporary folder (default: the system temp folder)")
    p.add_argument("--max-inflight", type=int, default=MAX_INFLIGHT,
                   help=f"outbound calls allowed in flight at once (default {MAX_INFLIGHT})")
    p.add_argument("--job-timeout", type=float, default=JOB_TIMEOUT_S,
                   help=f"seconds one background job may take (default {int(JOB_TIMEOUT_S)})")
    p.add_argument("--swarm-timeout", type=float, default=SWARM_TIMEOUT_S,
                   help=f"seconds the swarm run may take (default {int(SWARM_TIMEOUT_S)})")
    return p


def run(args, out=None, err=None, *, hard_exit: bool = False) -> int:
    out, err = out or sys.stdout, err or sys.stderr
    redactor = Redactor()

    def say(line: str) -> None:
        print(redactor.clean(line), file=err, flush=True)

    if args.list:
        print(list_features(), file=out)
        return EXIT_OK
    only = [name.strip() for chunk in args.only for name in chunk.split(",") if name.strip()]
    saved_env = dict(os.environ)
    tmp: Path | None = None
    check: Check | None = None
    code = EXIT_REFUSED
    clean_stop = True
    report: dict | None = None
    try:
        if not args.env_file:
            raise Refused("--env-file is required (the env file the portal uses)")
        if args.max_inflight < 1:
            raise Refused("--max-inflight must be at least 1")
        chosen, left_out = select(only, args.skip_slow)
        try:
            env_values = read_env_file(args.env_file)
        except (OSError, UnicodeError) as exc:
            raise Refused(f"cannot read the env file: {type(exc).__name__}") from None
        from balm.core.config import ENV_DEFAULTS

        real_data_dir = env_values.get("BALM_DATA_DIR") or dict(ENV_DEFAULTS)["BALM_DATA_DIR"]
        tmp = make_tmp(real_data_dir, args.tmp_root)
        settings = build_settings(env_values, tmp)
        redactor = Redactor(settings.ai_key_file)
        from balm.core import ai as ai_mod
        from balm.core.config import host_port_of

        def where(base: str) -> str:
            try:
                return host_port_of(base) if base else ""
            except Exception:  # noqa: BLE001
                return "invalid"

        say(f"BALM AI self-check: environment {settings.env}; temporary instance in {tmp}; "
            f"gate key file {key_file_state(settings)}; {len(chosen)} feature(s).")
        started = time.monotonic()
        check = Check(settings, tmp, max_inflight=args.max_inflight, job_timeout=args.job_timeout,
                      swarm_timeout=args.swarm_timeout, say=say)
        check.start()
        results: dict[str, Result] = {}
        try:
            for n, f in enumerate(chosen, 1):
                say(f"[{n}/{len(chosen)}] {f.id} — {f.title}")
                res = run_feature(check, f)
                results[f.id] = res
                note = f"{res.error_code}: {res.error_message}" if res.result == FAIL else res.error_message
                say(f"      {res.result}  {res.seconds:.1f} s  {res.calls} call(s)" + (f"  {note}" if note else ""))
        except (KeyboardInterrupt, Interrupted):
            say("interrupted: stopping and removing the temporary folder")
            code = EXIT_INTERRUPTED
        rows = []
        for f in FEATURES:
            if f.id in results:
                rows.append(results[f.id].as_dict())
            elif f.id in left_out:
                rows.append(Result(f.id, f.title, f.caller, SKIPPED, error_message=left_out[f.id]).as_dict())
        counts = {state: sum(1 for r in rows if r["result"] == state) for state in (OK, FAIL, OFF, SKIPPED)}
        report = {
            "ok": counts[FAIL] == 0 and code != EXIT_INTERRUPTED and len(results) == len(chosen),
            "environment": settings.env, "gate": where(settings.ai_base), "literature": where(settings.lit_base),
            "chat_alias": settings.ai_chat_model, "vision_alias": settings.ai_vision_model,
            "reason_alias": ai_mod.MODELS["reason"], "deployment_check": settings.env == "prod",
            "pinned_deployments": {alias: list(ids) for alias, ids in ai_mod.DEPLOYMENT_IDS.items()},
            "key_file": key_file_state(settings),
            "seconds": round(time.monotonic() - started, 1), "peak_inflight": check.recorder.peak_inflight,
            "counts": counts, "features": rows, "tmp_kept": str(tmp) if args.keep else None,
            "transport_warnings": settings.transport_warnings(),
        }
        if code != EXIT_INTERRUPTED:
            code = EXIT_OK if report["ok"] else EXIT_FAILED
    except Refused as refusal:
        say(f"REFUSED: {refusal}")
        code = EXIT_REFUSED
    except (KeyboardInterrupt, Interrupted):
        say("interrupted: removing the temporary folder")
        code = EXIT_INTERRUPTED
    except Exception as exc:  # noqa: BLE001 — e.g. the application could not be built
        say(f"STOPPED: the self-check could not run ({type(exc).__name__}: {exc})"[:400])
        code = EXIT_REFUSED
    finally:
        if check is not None:
            clean_stop = check.stop()
        if tmp is not None and not args.keep:
            shutil.rmtree(tmp, ignore_errors=True)
        os.environ.clear()
        os.environ.update(saved_env)
    if report is not None:
        text = json.dumps(report, indent=2, sort_keys=True) if args.json else render_table(report)
        print(redactor.clean(text), file=out, flush=True)
    if not clean_stop and hard_exit:
        # A worker is still inside a model call. Nothing may be left behind and
        # nothing more may be written: remove the folder once more and leave now.
        if tmp is not None and not args.keep:
            shutil.rmtree(tmp, ignore_errors=True)
        try:
            out.flush()
            err.flush()
        finally:
            os._exit(code)
    return code


def _raise_interrupted(_signum, _frame):
    raise Interrupted()


def main(argv=None) -> int:
    # Running as a script does not place the release root on sys.path.
    root = str(Path(__file__).resolve().parents[1])
    if root not in sys.path:
        sys.path.insert(0, root)
    args = build_parser().parse_args(argv)
    for name in ("SIGTERM", "SIGHUP"):
        if hasattr(signal, name):
            try:
                signal.signal(getattr(signal, name), _raise_interrupted)
            except ValueError:  # not the main thread (embedded use)
                pass
    return run(args, hard_exit=True)


if __name__ == "__main__":
    raise SystemExit(main())
