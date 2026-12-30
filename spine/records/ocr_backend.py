"""ocr_backend.py — clean wave-2 OCR interface stub (wave 1: text layer only).

Wave 2 implements a backend whose extract() turns image bytes into text.
Runtime code touches OCR ONLY through get_ocr_backend(); nothing here makes
network calls or touches GPUs directly (any future GPU OCR rides the gate).
"""
from __future__ import annotations


class OcrBackend:
    name = "stub"
    available_flag = False

    def available(self) -> bool:
        return self.available_flag

    def extract(self, data: bytes) -> str:
        raise NotImplementedError(
            "OCR is wave 2; wave 1 accepts text-layer PDFs and plain text only")


_BACKEND = OcrBackend()


def get_ocr_backend() -> OcrBackend:
    return _BACKEND


def register_backend(backend: OcrBackend) -> None:
    global _BACKEND
    _BACKEND = backend
