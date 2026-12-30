"""balm.lanes.labs.engine.rows — the extraction row model shared by all voters."""
from __future__ import annotations

from dataclasses import dataclass, field, asdict


@dataclass
class Row:
    """One lab result line as seen by ONE voter (parser or model)."""
    name_raw: str
    value_raw: str
    unit_raw: str | None = None
    range_raw: str | None = None
    flag_raw: str | None = None
    page: int = 1
    line_no: int = 0
    collected: str | None = None      # ISO date when the row itself carries one
    panel_hint: str | None = None
    specimen_hint: str | None = None
    conf: float = 0.9
    note: str | None = None           # e.g. corrected-marker provenance
    # a model row: is its value printed in the text the model read? (None: no text to
    # check it against, a photo.) A row only the model returned is refused when it is not.
    printed: bool | None = None

    def key(self) -> str:
        return f"{self.page}:{self.line_no}"


@dataclass
class DocText:
    """Text-layer pages from any text-bearing source (PDF/CSV/image-model)."""
    pages: list[list[str]] = field(default_factory=list)
    collected_hint: str | None = None
    panel_hint: str | None = None
    lab_hint: str | None = None
    n_pages: int = 0
    # Each page's words with where they sit on it (pdf_text.Word), for the
    # readers that need columns: a trend table (trend.py) and the text the
    # model voter reads. Empty for a source without positions.
    words: list[list] = field(default_factory=list)

    def lines(self):
        for pno, lines in enumerate(self.pages, start=1):
            for i, ln in enumerate(lines):
                yield pno, i, ln


def row_to_dict(r: Row) -> dict:
    return asdict(r)
