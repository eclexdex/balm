"""Bounded memory-only multipart storage and process-local upload admission.

No tempfile, disk fallback, fileno or rollover. Admission reserves wire bytes, not
RSS: each request its declared Content-Length (the whole allowance when it declares
none), all of them together at most 513 MiB at the default 512 MiB file limit, the
same total as one full upload (ERRATA E38). A request holds its reservation through
its sync handler. BytesIO growth,
returned bytes, multipart/Unicode copies, ASGI frames and handler work require
additional RAM. Limits are per process, not across multiple server workers.
"""
from __future__ import annotations

from io import BytesIO
from threading import Lock
from datetime import datetime, timezone


class UploadMemoryLimit(Exception):
    """File bytes exceed the request's shared aggregate allowance."""


class UploadBusy(Exception):
    """Nonwaiting admission refused; never queue bodies in memory."""


class MemoryBudget:
    def __init__(self, limit: int):
        self.limit = limit
        self.used = 0

    def claim(self, size: int) -> None:
        if self.used + size > self.limit:
            raise UploadMemoryLimit()
        self.used += size


class MemoryUploadBuffer(BytesIO):
    """BinaryIO for Starlette UploadFile, with a shared pre-allocation cap.

    _rolled=False keeps Starlette's async methods on their in-memory path.
    BytesIO.fileno raises UnsupportedOperation; it can never spill, even if an
    integration explicitly asks for a descriptor. _max_size is NOT unlimited.
    """
    _rolled = False

    def __init__(self, budget: MemoryBudget):
        super().__init__()
        self._budget = budget
        self._length = 0
        self._max_size = budget.limit

    def write(self, data) -> int:
        size = len(data) if isinstance(data, (bytes, bytearray)) else memoryview(data).nbytes
        length = max(self._length, self.tell() + size)
        growth = length - self._length
        self._budget.claim(growth)
        try:
            written = super().write(data)
        except BaseException:
            self._budget.used -= growth
            raise
        self._length = length
        return written

    def truncate(self, size=None) -> int:
        result = super().truncate(size)
        length = min(self._length, result)  # BytesIO.truncate never expands.
        self._budget.used -= self._length - length
        self._length = length
        return result

    def close(self) -> None:
        if not self.closed:
            super().close()
            self._budget.used -= self._length
            self._length = 0


class UploadAdmission:
    """ERRATA E38: an upload reserves what it says it will send (its
    Content-Length; the full allowance only when it gives none), inside ONE
    byte budget the size of one full upload. So the memory envelope is what
    it was with one slot, and small uploads (a PDF, a few photos) no longer
    wait for each other: with one slot, anyone's upload refused everyone
    else's, while it was still arriving. A request that does not fit waits up
    to `wait_s` for room, before any of its body is read, and only then is
    refused."""

    def __init__(self, *, max_requests=16, max_bytes=513 * 1024 * 1024, wait_s=0.0):
        self.max_requests = max_requests
        self.max_bytes = max_bytes
        self.wait_s = wait_s
        self.active = 0
        self.reserved = 0
        self.accepted = 0
        self.refused = 0
        self.released = 0
        self.waited = 0
        self._lock = Lock()

    def _try(self, size: int):
        with self._lock:
            if size < 0 or self.active >= self.max_requests or self.reserved + size > self.max_bytes:
                return None
            self.active += 1
            self.reserved += size
            self.accepted += 1
        return _Lease(self, size)

    def acquire(self, size: int):
        lease = self._try(size)
        if lease is None:
            with self._lock:
                self.refused += 1
            raise UploadBusy()
        return lease

    async def acquire_wait(self, size: int):
        """acquire(), waiting up to wait_s for room first. A size that can
        never fit is refused at once. Nothing of the body is read here."""
        import asyncio
        import time

        lease = self._try(size)
        if lease is not None:
            return lease
        if size < 0 or size > self.max_bytes or self.wait_s <= 0:
            return self.acquire(size)
        with self._lock:
            self.waited += 1
        deadline = time.monotonic() + self.wait_s
        while time.monotonic() < deadline:
            await asyncio.sleep(0.2)
            lease = self._try(size)
            if lease is not None:
                return lease
        return self.acquire(size)

    def snapshot(self) -> dict:
        """Observed process-lifetime admission values; reserved bytes are NOT RSS."""
        with self._lock:
            return {"source_status": "observed",
                    "observed_at": datetime.now(timezone.utc).isoformat(),
                    "active": self.active, "reserved_bytes": self.reserved,
                    "limit_requests": self.max_requests, "limit_bytes": self.max_bytes,
                    "accepted": self.accepted, "refused": self.refused,
                    "released": self.released, "waited": self.waited}


class _Lease:
    def __init__(self, owner, size):
        self.owner, self.size = owner, size
        self.released = False

    def release(self) -> None:
        with self.owner._lock:
            if not self.released:
                self.owner.active -= 1
                self.owner.reserved -= self.size
                self.owner.released += 1
                self.released = True


class UploadBatch(list):
    """Own the admission lease until the sync handler actually stops using it.

    close() from a cancelled endpoint cannot release a running worker's lease.
    Conversely a worker scheduled after cancellation cannot use a closed batch.
    Direct parser callers must close their batch (GC is only a fallback).
    """
    def __init__(self, files, lease):
        super().__init__(files)
        self._lease = lease
        self._lock = Lock()
        self._running = False
        self._closed = False

    def _close_locked(self):
        self.clear()
        self._lease.release()
        self._closed = True

    def close(self) -> None:
        with self._lock:
            if not self._running and not self._closed:
                self._close_locked()

    def run(self, handler, rc):
        with self._lock:
            if self._closed:
                raise RuntimeError("upload unavailable")
            self._running = True
        try:
            return handler(rc)
        finally:
            with self._lock:
                self._running = False
                self._close_locked()

    def __del__(self):
        self.close()


# The portal's: a busy server makes an upload wait up to 30 s (nginx lets a
# proxied body sit 60 s) before it says it is busy.
UPLOAD_ADMISSION = UploadAdmission(wait_s=30.0)
