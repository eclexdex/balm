import json
from datetime import date
from hashlib import sha256
from io import BytesIO
from string import punctuation
from struct import error as StructError
from uuid import uuid4
from zipfile import BadZipFile, ZIP_STORED, ZipFile, ZipInfo

_MAX = 4 << 20
_FIELDS = set("id title date kind category tags collections note favorite review links pos".split())
_TYPES = {"related", "supports", "contradicts", "question", "research"}
_ESCAPE = str.maketrans({c: "\\" + c for c in punctuation})


def _check(ok):
    if not ok:
        raise ValueError("Invalid Atlas package or records")


def _text(s):
    _check(type(s) is str and len(s) <= _MAX)
    s.encode("utf-8")
    return s


def _validate(r):
    _check(type(r) is dict and r.keys() == _FIELDS)
    for name in ("id", "title", "date", "kind", "category", "note"):
        _text(r[name])
    _check(r["id"] and len(r["note"]) <= 8000)
    d = r["date"]
    _check(not d or date.fromisoformat(d).isoformat() == d)
    _check(type(r["favorite"]) is bool and type(r["review"]) is bool)
    p = r["pos"]
    _check(p is None or (type(p) is list and len(p) == 2 and
                         all(type(n) in (int, float) and 0 <= n <= 1000 for n in p)))
    for name in ("tags", "collections"):
        a = r[name]
        _check(type(a) is list and len(a) == len({_text(v) for v in a}))
    _check(all(all(path.split("/")) for path in r["collections"]))
    _check(type(r["links"]) is list)
    seen = set()
    for e in r["links"]:
        _check(type(e) is dict and e.keys() == {"to", "type", "why"})
        _check(_text(e["to"]) and _text(e["type"]) in _TYPES)
        sig = (e["to"], e["type"], _text(e["why"]))
        _check(sig not in seen)
        seen.add(sig)


def _json(obj):
    enc = json.JSONEncoder(ensure_ascii=False, allow_nan=False, sort_keys=True,
                           separators=(",", ":"))
    out = bytearray()
    for chunk in enc.iterencode(obj):
        out.extend(chunk.encode("utf-8"))
        _check(len(out) <= _MAX)
    return bytes(out)


def _label(title):
    return " ".join(title.split()).translate(_ESCAPE) or "Untitled"


def pack(rows) -> bytes:
    _check(type(rows) is list and len(rows) <= 100)
    for r in rows:
        _validate(r)
    keys = {r["id"]: f"n{i:03d}" for i, r in enumerate(rows, 1)}
    _check(len(keys) == len(rows))
    items = []
    for r in rows:
        item = r.copy()
        item["key"] = keys[item.pop("id")]
        del item["note"]
        item["links"] = [e | {"to": keys[e["to"]]} for e in r["links"] if e["to"] in keys]
        items.append(item)

    # Digest input: canonical metadata array followed by ordered binary MD digests.
    digest = sha256(_json(items))
    labels = {m["key"]: _label(m["title"][:80]) for m in items}
    docs = {}
    expanded = 0
    for m, r in zip(items, rows):
        body = bytearray(f'# {_label(m["title"])}\n', "utf-8")
        for edge in m["links"]:
            to = edge["to"]
            body.extend(f'- [{edge["type"]}: {labels[to]}]({to}.md)\n'.encode())
            _check(len(body) <= _MAX)
        body.extend(b"\n" + r["note"].encode())
        expanded += len(body)
        _check(expanded <= _MAX)
        digest.update(sha256(body).digest())
        docs[m["key"] + ".md"] = bytes(body)

    manifest = _json(dict(version=1, rows=items, sha256=digest.hexdigest()))
    _check(expanded + len(manifest) <= _MAX)
    out = BytesIO()
    with ZipFile(out, "w") as z:
        for name, data in ({"manifest.json": manifest} | docs).items():
            info = ZipInfo(name)
            info.create_system = 3
            z.writestr(info, data, compress_type=ZIP_STORED)
    _check(out.tell() <= _MAX)
    return out.getvalue()


def unpack(raw: bytes) -> list[dict]:
    _check(type(raw) is bytes and 22 <= len(raw) <= _MAX)
    try:
        with ZipFile(BytesIO(raw)) as z:
            files = z.infolist()
            _check(1 <= len(files) <= 101)
            _check(all(f.compress_type == ZIP_STORED and f.compress_size == f.file_size
                       and not f.flag_bits for f in files))
            _check(sum(f.file_size for f in files) <= _MAX)
            keys = [f"n{i:03d}" for i in range(1, len(files))]
            _check(z.namelist() == ["manifest.json"] + [k + ".md" for k in keys])
            meta = json.loads(z.read("manifest.json").decode("utf-8"))
            _check(type(meta) is dict and meta["version"] == 1)
            rows = meta["rows"]
            _check(type(rows) is list and len(rows) == len(keys))
            for key, r in zip(keys, rows):
                _check(type(r) is dict and r.pop("key") == key)
                _check("id" not in r and "note" not in r)
                r["id"] = key
                r["note"] = z.read(key + ".md").decode("utf-8").split("\n\n", 1)[1]
        # Exact reconstruction checks hashes, headers, metadata and graph closure.
        _check(pack(rows) == raw)
    except (BadZipFile, LookupError, TypeError, ValueError, RuntimeError,
            OSError, EOFError, OverflowError, StructError) as exc:
        raise ValueError("Invalid Atlas archive") from exc

    namespace = uuid4().hex
    ids = {k: f"{namespace}:{k}" for k in keys}
    for r in rows:
        r["id"] = ids[r["id"]]
        for edge in r["links"]:
            edge["to"] = ids[edge["to"]]
    return rows
