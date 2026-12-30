"""SPEC-01: synthetic open-file witnesses, not post-request marker scans."""
from __future__ import annotations

import asyncio
import io
import os
from pathlib import Path
import runpy
import secrets
import socket
import stat
import tempfile
import threading
from types import SimpleNamespace

import pytest
from starlette.datastructures import Headers, UploadFile
from starlette.testclient import TestClient

from balm.core import jobs
from balm import lanes
from balm.core import ai, auth, crypto, sessions
from balm.core.config import Settings
from balm.core import db as db_mod
from balm.core import web
from balm.core import upload_sink as sink


MIB = 1024 * 1024
MARKER = b"SPEC_SYNTHETIC_GENOMIC_MARKER_7631"
BOUNDARY = b"upload-synthetic-boundary"
END = b"\r\n--" + BOUNDARY + b"--\r\n"


def part(name="file", filename="synthetic.vcf"):
    return (b"--" + BOUNDARY + b'\r\nContent-Disposition: form-data; name="'
            + name.encode() + b'"; filename="' + filename.encode()
            + b'"\r\nContent-Type: text/plain\r\n\r\n')


def request_for(stream):
    return SimpleNamespace(headers=Headers({"Content-Type": "multipart/form-data; boundary="
                                           + BOUNDARY.decode()}), stream=stream, scope={})


def settings(cap_mb=512):
    return SimpleNamespace(upload_max_mb=cap_mb)


def capture_files(monkeypatch):
    files = []
    original = web._UploadParser.on_headers_finished

    def capture(self):
        original(self)
        if self._current_part.file is not None:
            files.append(self._current_part.file)

    monkeypatch.setattr(web._UploadParser, "on_headers_finished", capture)
    return files


def no_disk_backing(file):
    """Inspect the REAL backing while open, including forced fileno/rollover."""
    assert not file.closed
    try:
        fd = file.fileno()
    except (io.UnsupportedOperation, OSError):
        fd = None
    if fd is not None:
        info = os.fstat(fd)
        assert not stat.S_ISREG(info.st_mode) or MARKER not in os.pread(fd, len(MARKER) + 128, 0), \
            "synthetic plaintext is present in the actual open regular file"
        pytest.fail("memory-only multipart storage must not expose a disk fd")
    if hasattr(file, "rollover"):
        with pytest.raises(io.UnsupportedOperation):
            file.rollover()
    assert not getattr(file, "_rolled", False)


def close_batch(batch):
    if hasattr(batch, "close"):
        batch.close()


@pytest.fixture(autouse=True)
def offline_and_clean_admission(monkeypatch):
    """No socket/DNS egress and a leak assertion independent of test ordering."""
    original = socket.socket.connect

    def connect(self, address):
        if self.family in (socket.AF_INET, socket.AF_INET6):
            pytest.fail("offline test attempted INET connection")
        return original(self, address)

    def refuse(*args, **kwargs):
        pytest.fail("offline test attempted DNS/INET connection")

    monkeypatch.setattr(socket.socket, "connect", connect)
    monkeypatch.setattr(socket.socket, "connect_ex", refuse)
    monkeypatch.setattr(socket, "getaddrinfo", refuse)
    admission = sink.UploadAdmission()
    monkeypatch.setattr(web, "UPLOAD_ADMISSION", admission)
    yield admission
    assert admission.active == 0, "upload admission lease leaked"
    assert admission.reserved == 0


def forbid_tempfiles(monkeypatch):
    def refuse(*args, **kwargs):
        pytest.fail("multipart tried to create temporary disk/spooled storage")

    import starlette.formparsers as fp
    for name in ("TemporaryFile", "NamedTemporaryFile", "SpooledTemporaryFile"):
        monkeypatch.setattr(tempfile, name, refuse)
    monkeypatch.setattr(fp, "SpooledTemporaryFile", refuse)


def endpoint(handler, cap_mb=512):
    return web.make_endpoint(handler, settings=settings(cap_mb), app_ref={"app": SimpleNamespace()},
                             role="member", upload=True, require_auth=False)


def test_over_1mib_inflight_and_finished_backing_is_never_plaintext(monkeypatch):
    files = capture_files(monkeypatch)
    body = MARKER + b"A" * (2 * MIB - len(MARKER))
    states = []

    async def stream():
        yield part()
        yield body
        assert len(files) == 1
        no_disk_backing(files[0].file)
        assert files[0].size == len(body)
        states.append("inflight")
        yield END

    original_read = UploadFile.read

    async def observe_read(self, size=-1):
        no_disk_backing(self.file)
        states.append("finished_before_read")
        return await original_read(self, size)

    monkeypatch.setattr(UploadFile, "read", observe_read)
    result = asyncio.run(web._parse_uploads(request_for(stream), settings()))
    try:
        assert result[0].data == body
        assert result[0].field == "file"
        assert result[0].filename == "synthetic.vcf"
        assert result[0].mime == "text/plain"
        assert states == ["inflight", "finished_before_read"]
        assert all(f.file.closed for f in files)
    finally:
        close_batch(result)


@pytest.mark.parametrize("completed_prefix", [False, True])
def test_truncated_batch_closes_every_created_file(monkeypatch, completed_prefix):
    files = capture_files(monkeypatch)

    async def stream():
        yield part()
        yield MARKER + b"A" * (2 * MIB)
        no_disk_backing(files[0].file)
        if completed_prefix:
            yield b"\r\n" + part(name="second")
            yield MARKER + b"B" * (2 * MIB)
            no_disk_backing(files[1].file)
        # EOF without on_end, including the case with an already completed file.

    with pytest.raises(web.BadRequest, match="incomplete multipart"):
        asyncio.run(web._parse_uploads(request_for(stream), settings()))
    assert files
    assert all(f.file.closed for f in files), "unfinished parts must close too"


def test_real_production_records_api_never_has_plaintext_spool(monkeypatch, tmp_path):
    # Alpha genomic processing is unavailable; keep this upload-security
    # witness on the enabled real PDF custody route, not dev/fake genomics.
    key = tmp_path / "generated-synthetic-master.key"
    key.write_bytes(secrets.token_bytes(32))
    key.chmod(0o400)
    configured = Settings(env="prod", data_dir=str(tmp_path / "data"), master_key_file=str(key),
                          public_origin="https://upload.fixture.test", upload_max_mb=512,
                          ai_base="", lit_base="", ai_key_file="", ai_allowlist=(),
                          asr_base="", tts_base="")
    app = web.create_app(configured)
    try:
        with TestClient(app, base_url=configured.public_origin) as client:
            assert [lane.id for lane in app.state.lanes] == lanes.ENABLED and len(app.state.lanes) == 21
            assert type(app.state.ai) is ai.AIClient and type(app.state.lit) is ai.LitClient
            user = auth._create_user("spool@upload.fixture.test", "member", "Synthetic upload", "Synthetic-Upload-Only-42!")
            crypto.keyring.for_user(user["id"])
            session = sessions.create(user["id"], idle_s=configured.session_idle_s, abs_s=configured.session_abs_s)
            headers = {"Cookie": "__Host-balm_s=" + session["id"], "Origin": configured.public_origin,
                       "X-BALM-CSRF": session["csrf"]}
            body = runpy.run_path(str(Path(__file__).with_name("test_alpha_intake.py")))["pdf_bytes"](2 * MIB)
            assert len(body) == 2 * MIB and body.startswith(b"%PDF-1.4")
            original = UploadFile.write
            observations = []

            async def observe(self, data):
                await original(self, data)
                if self.size > MIB:
                    no_disk_backing(self.file)
                    observations.append(self.size)

            monkeypatch.setattr(UploadFile, "write", observe)
            files = capture_files(monkeypatch)
            forbid_tempfiles(monkeypatch)
            response = client.post("/api/records/documents", headers=headers,
                                   files=[("file", ("synthetic.pdf", body, "application/pdf"))])
            assert response.status_code == 200, response.text
            assert observations and max(observations) == len(body)
            assert all(f.file.closed for f in files)
            record = response.json()["data"][0]["document"]
            assert app.state.blobs.get(user["id"], db_mod.get_db().execute(
                "SELECT blob_id FROM records_documents WHERE id=?", (record["id"],)).fetchone()[0]) == body
            # ERRATA E22 amendment: storing queues one records.text job (text read without a model,
            # through pipes, never a spool file); nothing else may be queued by an upload
            kinds = [r[0] for r in db_mod.get_db().execute("SELECT kind FROM jobs")]
            assert [k for k in kinds if k != "records.text"] == [] and kinds.count("records.text") <= 1
    finally:
        jobs.stop()
        assert not any(thread.is_alive() for thread in jobs._THREADS)
        db_mod.close_all()


def test_no_tempfile_factory_even_for_forced_fileno(monkeypatch):
    forbid_tempfiles(monkeypatch)
    files = capture_files(monkeypatch)

    async def stream():
        yield part()
        yield MARKER + b"A" * (2 * MIB)
        no_disk_backing(files[0].file)
        yield END

    result = asyncio.run(web._parse_uploads(request_for(stream), settings()))
    try:
        assert result[0].data.startswith(MARKER)
        assert all(f.file.closed for f in files)
    finally:
        result.close()


def test_memory_sink_binaryio_semantics_and_shared_growth_cap(monkeypatch):
    forbid_tempfiles(monkeypatch)
    budget = sink.MemoryBudget(20)
    one, two = sink.MemoryUploadBuffer(budget), sink.MemoryUploadBuffer(budget)
    try:
        upload = UploadFile(one, size=0, filename="synthetic.bin")

        async def exercise():
            await upload.write(b"0123456789")
            await upload.seek(3)
            assert await upload.read(4) == b"3456"
            await upload.seek(0)
            await upload.write(b"XYZ")
            await upload.seek(0)
            assert await upload.read() == b"XYZ3456789"
            assert upload.size == 13  # Starlette counts bytes written, not file length.

        asyncio.run(exercise())
        assert budget.used == 10
        assert two.write(b"abcdefghij") == 10
        assert budget.used == 20
        with pytest.raises(sink.UploadMemoryLimit):
            two.write(b"!")
        one.truncate(5)
        assert budget.used == 15
        two.write(b"12345")
        assert budget.used == 20
        no_disk_backing(one)
        no_disk_backing(two)
        one.seek(30)
        with pytest.raises(sink.UploadMemoryLimit):
            one.write(b"sparse")
        two.close()
        assert budget.used == 5
        one.seek(0)
        # len(view)==6, but nbytes==24; this must not bypass the byte budget.
        with pytest.raises(sink.UploadMemoryLimit):
            one.write(memoryview(b"s" * 24).cast("I"))
        assert budget.used == 5
    finally:
        one.close()
        two.close()
    assert budget.used == 0
    with pytest.raises(ValueError):
        one.write(b"closed")


@pytest.mark.parametrize("sizes,accepted", [([MIB], True), ([MIB + 1], False),
                                          ([MIB // 2, MIB // 2], True),
                                          ([MIB // 2, MIB // 2 + 1], False)])
def test_file_cap_is_aggregate_and_exact_before_write(monkeypatch, sizes, accepted):
    files = capture_files(monkeypatch)
    writes = []
    original = sink.MemoryUploadBuffer.write

    def observe(self, data):
        result = original(self, data)
        writes.append(self._budget.used)
        return result

    monkeypatch.setattr(sink.MemoryUploadBuffer, "write", observe)

    async def stream():
        for index, size in enumerate(sizes):
            yield (b"\r\n" if index else b"") + part(name="same")
            yield b"A" * size
        yield END

    if accepted:
        result = asyncio.run(web._parse_uploads(request_for(stream), settings(1)))
        try:
            assert [len(f.data) for f in result] == sizes
            assert [f.field for f in result] == ["same"] * len(sizes)
        finally:
            result.close()
    else:
        with pytest.raises(web.TooLarge):
            asyncio.run(web._parse_uploads(request_for(stream), settings(1)))
    assert files and all(f.file.closed for f in files)
    assert writes and max(writes) <= MIB


def test_over_1mib_multifile_aggregate_rejection_never_spools(monkeypatch):
    forbid_tempfiles(monkeypatch)
    files = capture_files(monkeypatch)

    async def stream():
        yield part()
        yield MARKER + b"A" * (2 * MIB - len(MARKER))
        no_disk_backing(files[0].file)
        yield b"\r\n" + part(name="second")
        yield MARKER + b"B" * (MIB - len(MARKER))
        no_disk_backing(files[0].file)
        no_disk_backing(files[1].file)
        assert files[1].file._budget.used == 3 * MIB
        yield b"!"  # neither file exceeds 3 MiB, but the batch now does
        yield END

    with pytest.raises(web.TooLarge):
        asyncio.run(web._parse_uploads(request_for(stream), settings(3)))
    assert len(files) == 2 and all(f.file.closed for f in files)


def test_parser_aggregate_guard_rejects_before_queueing_over_cap():
    async def empty():
        if False:
            yield b""

    parser = web._UploadParser(Headers(), empty(), file_cap=8)
    file = sink.MemoryUploadBuffer(parser._memory)
    try:
        parser._current_part.file = UploadFile(file, size=0)
        parser.on_part_data(b"123456", 0, 6)
        assert len(parser._file_parts_to_write) == 1
        with pytest.raises(sink.UploadMemoryLimit):
            parser.on_part_data(b"789", 0, 3)
        assert len(parser._file_parts_to_write) == 1
        assert file.tell() == 0
    finally:
        file.close()


def test_one_large_asgi_frame_is_fed_in_bounded_slices(monkeypatch):
    writes = []
    original = UploadFile.write

    async def observe(self, data):
        writes.append(len(data))
        return await original(self, data)

    monkeypatch.setattr(UploadFile, "write", observe)

    async def stream():
        yield part() + MARKER + b"A" * (3 * MIB) + END

    result = asyncio.run(web._parse_uploads(request_for(stream), settings()))
    try:
        assert len(result[0].data) == 3 * MIB + len(MARKER)
        assert max(writes) <= 64 * 1024
        assert len(writes) > 1
    finally:
        result.close()


@pytest.mark.parametrize("chunk_size", [1, 7, 65536])
def test_real_parser_keeps_fields_duplicate_names_headers_and_seek(monkeypatch, chunk_size):
    parsers = []
    original = web._UploadParser.parse

    async def observe(self):
        form = await original(self)
        assert form.getlist("note") == ["synthetic note"]
        values = form.getlist("same")
        assert len(values) == 2
        assert all(isinstance(v, UploadFile) for v in values)
        for value in values:
            assert isinstance(value, UploadFile)
            assert value.file.tell() == 0
            assert value.content_type == "text/plain"
            assert await value.read(2) == b"AB"
            await value.seek(0)
        parsers.append(self)
        return form

    monkeypatch.setattr(web._UploadParser, "parse", observe)
    body = (b"--" + BOUNDARY + b'\r\nContent-Disposition: form-data; name="note"\r\n\r\nsynthetic note\r\n'
            + part("same", "synthetic-a.txt") + b"ABC\r\n"
            + part("same", "synthetic-b.txt") + b"ABCDE" + END)

    async def stream():
        for index in range(0, len(body), chunk_size):
            yield body[index:index + chunk_size]

    result = asyncio.run(web._parse_uploads(request_for(stream), settings()))
    try:
        assert [f.data for f in result] == [b"ABC", b"ABCDE"]
        assert [f.filename for f in result] == ["synthetic-a.txt", "synthetic-b.txt"]
        assert parsers[0].finished
    finally:
        result.close()


@pytest.mark.parametrize("ending", ["abort", "disconnect", "malformed", "big_field", "wire", "cancel"])
def test_invalid_stream_after_large_completed_prefix_closes_all(monkeypatch, caplog, ending):
    from starlette.requests import ClientDisconnect

    files = capture_files(monkeypatch)

    async def stream():
        yield part()
        yield MARKER + b"A" * (2 * MIB)
        no_disk_backing(files[0].file)
        if ending == "abort":
            raise RuntimeError("SYNTHETIC_PRIVATE_ABORT_BODY_FILENAME")
        if ending == "disconnect":
            raise ClientDisconnect()
        if ending == "cancel":
            raise asyncio.CancelledError()
        if ending == "malformed":
            yield b"\r\n--" + BOUNDARY + b"\r\nInvalid Header: SYNTHETIC_PRIVATE_HEADER\r\n\r\n"
        elif ending == "big_field":
            yield (b"\r\n--" + BOUNDARY + b'\r\nContent-Disposition: form-data; name="field"\r\n\r\n')
            yield b"B" * (MIB + 1)
        else:
            yield END
            yield b"X" * (5 * MIB)  # epilogue counts toward wire, too.

    expected = {"abort": RuntimeError, "disconnect": ClientDisconnect, "cancel": asyncio.CancelledError,
                "malformed": web.BadRequest, "big_field": web.BadRequest, "wire": web.TooLarge}[ending]
    with pytest.raises(expected):
        asyncio.run(web._parse_uploads(request_for(stream), settings(4)))
    assert files and all(f.file.closed for f in files)
    assert "SYNTHETIC_PRIVATE" not in caplog.text


def test_admission_counts_and_bytes_are_both_nonwaiting():
    admission = sink.UploadAdmission(max_requests=2, max_bytes=20)
    one = admission.acquire(11)
    try:
        with pytest.raises(sink.UploadBusy):
            admission.acquire(10)  # byte budget, despite available request slot
        two = admission.acquire(9)
        try:
            assert (admission.active, admission.reserved) == (2, 20)
            with pytest.raises(sink.UploadBusy):
                admission.acquire(0)  # request count, despite zero byte request
        finally:
            two.release()
            two.release()
        assert (admission.active, admission.reserved) == (1, 11)
    finally:
        one.release()
    with pytest.raises(sink.UploadBusy):
        admission.acquire(21)
    assert (admission.active, admission.reserved) == (0, 0)


def test_default_admission_is_one_full_size_budget_shared_by_many_requests():
    # Do not reserve two full 512 MiB requests: the measured two-parser RSS
    # exceeded the portal's envelope. ERRATA E38: the byte budget is still
    # one full upload, but requests reserve what they declare, so small ones
    # no longer refuse each other.
    admission = sink.UploadAdmission()
    assert admission.max_requests == 16
    assert admission.max_bytes == 513 * MIB
    lease = admission.acquire(513 * MIB)
    try:
        with pytest.raises(sink.UploadBusy):
            admission.acquire(1)  # a full-size upload still has the budget to itself
    finally:
        lease.release()
    small = [admission.acquire(5 * MIB) for _ in range(16)]
    try:
        assert admission.active == 16 and admission.reserved == 80 * MIB
        with pytest.raises(sink.UploadBusy):
            admission.acquire(1)  # the request count still bounds it
    finally:
        for one in small:
            one.release()
    assert admission.active == admission.reserved == 0
    assert sink.UPLOAD_ADMISSION.wait_s == 30.0 and sink.UPLOAD_ADMISSION.max_bytes == 513 * MIB


def test_a_request_that_does_not_fit_waits_for_room_then_says_busy():
    admission = sink.UploadAdmission(max_requests=4, max_bytes=100, wait_s=1.0)
    held = admission.acquire(80)

    async def later_release():
        await asyncio.sleep(0.3)
        held.release()

    async def scenario():
        waiter = asyncio.create_task(admission.acquire_wait(50))
        await later_release()
        return await waiter

    lease = asyncio.run(scenario())
    assert admission.waited == 1 and admission.reserved == 50
    lease.release()
    held = admission.acquire(80)
    try:
        with pytest.raises(sink.UploadBusy):
            asyncio.run(admission.acquire_wait(50))  # nobody makes room: busy after the wait
        with pytest.raises(sink.UploadBusy):
            asyncio.run(admission.acquire_wait(101))  # can never fit: at once
    finally:
        held.release()


def test_a_request_reserves_its_declared_length_and_is_held_to_it(offline_and_clean_admission):
    admission = offline_and_clean_admission
    body = part() + MARKER + END
    seen = []

    async def stream():
        yield body

    def declared(n):
        return SimpleNamespace(headers=Headers({"Content-Type": "multipart/form-data; boundary=" + BOUNDARY.decode(),
                                                "Content-Length": str(n)}), stream=stream, scope={})

    original = admission._try

    def spy(size):
        seen.append(size)
        return original(size)

    admission._try = spy
    batch = asyncio.run(web._parse_uploads(declared(len(body)), settings()))
    try:
        assert seen == [len(body)] and admission.reserved == len(body)
        assert batch[0].data == MARKER
    finally:
        batch.close()
    # two people uploading at once: the second is let in while the first is still held
    first = asyncio.run(web._parse_uploads(declared(len(body)), settings()))
    try:
        second = asyncio.run(web._parse_uploads(declared(len(body)), settings()))
        try:
            assert admission.active == 2 and admission.reserved == 2 * len(body)
            assert first[0].data == second[0].data == MARKER
        finally:
            second.close()
    finally:
        first.close()
    with pytest.raises(web.TooLarge):  # a body longer than it said
        asyncio.run(web._parse_uploads(declared(len(body) - 5), settings()))
    with pytest.raises(web.TooLarge):  # says more than the allowance: refused before any reading
        asyncio.run(web._parse_uploads(declared(513 * MIB + web.JSON_MAX_BYTES + 1), settings()))
    assert admission.active == admission.reserved == 0


def test_finished_payload_holds_admission_until_closed(offline_and_clean_admission):
    admission = offline_and_clean_admission
    # Exercise a synthetic two-slot policy as well as the one-slot default.
    admission.max_requests = 2
    admission.max_bytes = 1026 * MIB
    consumed = []

    async def stream():
        consumed.append(True)
        yield part() + MARKER + END

    one = asyncio.run(web._parse_uploads(request_for(stream), settings()))
    two = asyncio.run(web._parse_uploads(request_for(stream), settings()))
    try:
        assert (admission.active, admission.reserved) == (2, 1026 * MIB)
        with pytest.raises(web.ApiError) as raised:
            asyncio.run(web._parse_uploads(request_for(stream), settings()))
        assert raised.value.status == 503 and raised.value.code == "upload_busy"
        assert len(consumed) == 2  # rejected body was never read
        one.close()
        three = asyncio.run(web._parse_uploads(request_for(stream), settings()))
        try:
            assert three[0].data == MARKER
            assert admission.active == 2
        finally:
            three.close()
    finally:
        one.close()
        two.close()


def test_cancellation_midstream_frees_sink_and_admission(monkeypatch, offline_and_clean_admission):
    files = capture_files(monkeypatch)

    async def scenario():
        reached = asyncio.Event()
        hold = asyncio.Event()

        async def stream():
            yield part()
            yield MARKER + b"A" * (2 * MIB)
            no_disk_backing(files[0].file)
            reached.set()
            await hold.wait()
            yield END

        task = asyncio.create_task(web._parse_uploads(request_for(stream), settings()))
        try:
            await asyncio.wait_for(reached.wait(), 3)
            assert offline_and_clean_admission.active == 1
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
            assert all(f.file.closed for f in files)
            assert offline_and_clean_admission.active == 0
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    asyncio.run(scenario())


def test_cancellation_during_large_single_frame_has_checkpoint(monkeypatch):
    files = capture_files(monkeypatch)
    original = UploadFile.write
    sizes = []

    async def cancel(self, data):
        await original(self, data)
        sizes.append(self.size)
        if self.size >= MIB:
            task = asyncio.current_task()
            assert task is not None
            task.cancel()

    monkeypatch.setattr(UploadFile, "write", cancel)

    async def stream():
        yield part() + MARKER + b"A" * (8 * MIB) + END

    with pytest.raises(asyncio.CancelledError):
        asyncio.run(web._parse_uploads(request_for(stream), settings()))
    assert max(sizes) < 2 * MIB
    assert all(f.file.closed for f in files)


def test_cancellation_during_finished_read_closes_sinks(monkeypatch):
    files = capture_files(monkeypatch)

    async def cancel(self, size=-1):
        no_disk_backing(self.file)
        raise asyncio.CancelledError()

    monkeypatch.setattr(UploadFile, "read", cancel)

    async def stream():
        yield part() + MARKER + b"A" * (2 * MIB) + END

    with pytest.raises(asyncio.CancelledError):
        asyncio.run(web._parse_uploads(request_for(stream), settings()))
    assert all(f.file.closed for f in files)


def test_cancelled_endpoint_does_not_release_running_sync_worker(monkeypatch, offline_and_clean_admission):
    admission = offline_and_clean_admission
    admission.max_requests = 1
    started, release, finished = threading.Event(), threading.Event(), threading.Event()
    seen = []

    def handler(rc):
        try:
            seen.append(rc.files()[0].data)
            started.set()
            assert release.wait(5), "test failed to release owned worker"
            assert rc.files()[0].data == MARKER
            return {"accepted": True}
        finally:
            finished.set()

    async def stream():
        yield part() + MARKER + END

    async def scenario():
        # Keep the real scope/batch alive like ASGI middleware can. Otherwise
        # __del__ could mask a missing explicit worker-completion release.
        request = request_for(stream)
        task = asyncio.create_task(endpoint(handler)(request))
        try:
            assert await asyncio.to_thread(started.wait, 3)
            task.cancel()  # native task cancellation can abandon a sync thread
            with pytest.raises(asyncio.CancelledError):
                await task
            assert admission.active == 1
            response = await endpoint(handler)(request_for(stream))
            assert response.status_code == 503
            assert seen == [MARKER]
        finally:
            release.set()
            assert await asyncio.to_thread(finished.wait, 3)
            await asyncio.gather(task, return_exceptions=True)
            for _ in range(3000):
                if admission.active == 0:
                    break
                await asyncio.sleep(0.001)
            assert admission.active == 0
            assert request.scope["balm"]["files"]._closed

    asyncio.run(scenario())


def test_cancel_before_worker_claim_releases_without_running_handler(monkeypatch):
    called = []

    async def scenario():
        scheduled = asyncio.Event()

        async def delay(func, *args):
            scheduled.set()
            await asyncio.Event().wait()

        monkeypatch.setattr(web, "run_in_threadpool", delay)

        async def stream():
            yield part() + MARKER + END

        task = asyncio.create_task(endpoint(lambda rc: called.append(True))(request_for(stream)))
        try:
            await asyncio.wait_for(scheduled.wait(), 3)
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        assert called == []

    asyncio.run(scenario())


def test_closed_batch_rejects_late_worker_claim_without_calling_handler():
    admission = sink.UploadAdmission(max_requests=1, max_bytes=10)
    batch = sink.UploadBatch([b"synthetic"], admission.acquire(10))
    calls = []
    batch.close()
    with pytest.raises(RuntimeError, match="upload unavailable"):
        batch.run(lambda rc: calls.append(True), None)
    assert calls == []
    assert (admission.active, admission.reserved) == (0, 0)


@pytest.mark.parametrize("parts_kind", ["files", "fields"])
def test_part_count_limits_keep_prior_parts_closed(monkeypatch, parts_kind):
    files = capture_files(monkeypatch)

    async def stream():
        yield part() + MARKER
        for _ in range(101):
            if parts_kind == "files":
                yield b"\r\n" + part() + MARKER
            else:
                yield (b"\r\n--" + BOUNDARY
                       + b'\r\nContent-Disposition: form-data; name="note"\r\n\r\nsynthetic')
        yield END

    with pytest.raises(web.BadRequest):
        asyncio.run(web._parse_uploads(request_for(stream), settings()))
    assert files and all(f.file.closed for f in files)


@pytest.mark.parametrize("failure", ["handler", "stream"])
def test_endpoint_errors_are_generic_and_release_resources(monkeypatch, caplog, failure):
    files = capture_files(monkeypatch)

    def handler(rc):
        raise RuntimeError("SYNTHETIC_PRIVATE_HANDLER_FILENAME_BODY")

    async def stream():
        yield part(filename="SYNTHETIC_PRIVATE_FILENAME.vcf")
        yield MARKER + b"A" * (2 * MIB)
        if failure == "stream":
            raise RuntimeError("SYNTHETIC_PRIVATE_STREAM_BODY")
        yield END

    response = asyncio.run(endpoint(handler)(request_for(stream)))
    assert response.status_code == 500
    assert response.body == b'{"ok":false,"error":{"code":"internal","message":"unexpected error"}}'
    assert all(f.file.closed for f in files)
    assert "SYNTHETIC_PRIVATE" not in caplog.text
    assert MARKER.decode() not in caplog.text
    assert "Traceback" not in caplog.text


def test_supported_200mib_input_is_not_shrunk_or_spooled(monkeypatch):
    """Actual parser load, not a repeated genomics ingestion benchmark."""
    forbid_tempfiles(monkeypatch)
    files = capture_files(monkeypatch)
    size = 200 * MIB
    block = b"A" * (64 * 1024)

    async def stream():
        yield part()
        yield MARKER
        remaining = size - len(MARKER)
        while remaining:
            chunk = block[:min(len(block), remaining)]
            yield chunk
            remaining -= len(chunk)
        assert files[0].size == size
        no_disk_backing(files[0].file)
        yield END

    result = asyncio.run(web._parse_uploads(request_for(stream), settings()))
    try:
        assert len(result[0].data) == size
        assert result[0].data[:len(MARKER)] == MARKER
        assert result[0].data[-len(block):] == block
        assert all(f.file.closed for f in files)
    finally:
        result.close()
