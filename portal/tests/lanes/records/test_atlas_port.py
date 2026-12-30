from io import BytesIO
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

import pytest

from balm.lanes.records.atlas_port import pack, unpack


def row(i=0, **changes):
    return dict(id=f"private:{i}", title="A title", date="2024-02-29", kind="pdf",
                category="Reading", tags=["α"], collections=["A/B"], note="\r\n# Note\n\né  ",
                favorite=True, review=False, pos=[0, 1000], links=[]) | changes


def test_round_trip():
    edges = [dict(to="private:1", type=t, why="A reason") for t in
             ("related", "supports", "contradicts", "question", "research")]
    a = row(links=edges + [dict(to="private:2", type="related", why="OMITTED")])
    b = row(1, title="[B](https://bad)", date="", pos=None)
    raw = pack([a, b])
    assert b"private:" not in raw and b"OMITTED" not in raw
    with ZipFile(BytesIO(raw)) as z:
        assert z.namelist() == ["manifest.json", "n001.md", "n002.md"]
        doc = z.read("n001.md").decode()
        assert doc.endswith(a["note"]) and doc.count("](n002.md)") == len(edges)
        assert "https:" not in doc + z.read("n002.md").decode()
    x, y = unpack(raw)
    assert x["id"] != y["id"] and {x["id"], y["id"]}.isdisjoint({a["id"], b["id"]})
    assert x == a | dict(id=x["id"], links=[e | {"to": y["id"]} for e in edges])
    assert y == b | {"id": y["id"]} and pack([x, y]) == raw
    assert unpack(raw)[0]["id"] != x["id"]
    assert len(a["links"]) == 6 and a["id"] == "private:0"


def test_limits():
    assert unpack(pack([])) == []
    rows = [row(i, note="🌿" * 8000) for i in range(100)]
    assert [r["note"] for r in unpack(pack(rows))] == [r["note"] for r in rows]
    with pytest.raises(ValueError):
        pack(rows + [row(100)])


@pytest.mark.parametrize("rows", [
    None, [{}], [row(), row()], [row(note="x" * 8001)], [row(category="x" * (4 << 20))],
    [row(date="2023-02-29")], [row(pos=[0, 1001])], [row(pos=[False, 1])],
    [row(pos=[0, float("nan")])], [row(review=1)], [row(tags="a")],
    [row(links=[dict(to="private:0", type="suggested", why="")])],
    [row(links=[{"to": "private:0"}])], [row(extra="unexpected")],
])
def test_reject_rows(rows):
    with pytest.raises(ValueError):
        pack(rows)


def archive(*parts, method=0):
    out = BytesIO()
    with ZipFile(out, "w") as z:
        for name, data in parts:
            info = ZipInfo(name)
            info.create_system = 3
            z.writestr(info, data, compress_type=method)
    return out.getvalue()


@pytest.mark.filterwarnings("ignore:Duplicate name")
def test_reject_archive():
    raw = pack([row()])
    with ZipFile(BytesIO(raw)) as z:
        m, d = [(name, z.read(name)) for name in z.namelist()]
    assert archive(m, d) == raw
    for bad in (b"", b"x" * ((4 << 20) + 1), raw[:-3], raw + b"?",
                raw.replace(b"Reading", b"reading"), archive(m), archive(m, d, d),
                archive(m, d, ("extra", b"x")), archive(m, ("../n001.md", d[1])),
                archive((m[0], b"{"), d), archive(m, (d[0], d[1] + b"x")),
                archive((m[0], m[1].replace(b"Reading", b"reading")), d),
                archive((m[0], m[1].replace(b"n001", b"evil")), d),
                archive(m, (d[0], b"x" * (4 << 20)), method=ZIP_DEFLATED)):
        with pytest.raises(ValueError):
            unpack(bad)
