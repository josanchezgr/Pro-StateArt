"""Importador de archivos RIS exportados a mano (Web of Science, ACM, IEEE, Wiley, Zotero...).

Estructura:   imports/<fuente>/*.ris      p. ej. imports/wos/busqueda1.ris
El nombre de la subcarpeta pasa a ser la fuente en el dashboard (acm, ieee, wos, sage, ...).
Se re-lee todo en cada ejecución; los duplicados se descartan por DOI/PMID.
"""
from __future__ import annotations

import hashlib
import os
import re
from datetime import date
from pathlib import Path
from typing import Iterator

from ..config import get_db_path
from ..text import norm
from .base import Collector, Item, dedupe_keywords
from .pubmed import _iso

_LINE = re.compile(r"^([A-Z][A-Z0-9])  ?-\s?(.*)$")
_DATE = re.compile(r"(\d{4})(?:[/\-.](\d{1,2}))?(?:[/\-.](\d{1,2}))?")


def imports_dir() -> Path:
    return Path(os.environ.get("IMPORTS_DIR") or Path(get_db_path()).parent / "imports")


def _source_name(folder: str) -> str:
    return re.sub(r"[^a-z0-9_-]+", "_", folder.lower()).strip("_") or "imports"


def _read(path: Path) -> str:
    raw = path.read_bytes()
    for enc in ("utf-8-sig", "cp1252", "latin-1"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", "ignore")


def parse_ris(text: str, source: str) -> list[Item]:
    items: list[Item] = []
    rec: dict[str, list[str]] = {}

    def flush():
        nonlocal rec
        if rec:
            it = _to_item(rec, source)
            if it:
                items.append(it)
        rec = {}

    for line in text.splitlines():
        m = _LINE.match(line.rstrip())
        if not m:
            continue
        tag, val = m.group(1), m.group(2).strip()
        if tag == "ER":
            flush()
        elif tag == "TY" and rec:      # registro sin ER final
            flush()
            rec.setdefault(tag, []).append(val)
        elif val:
            rec.setdefault(tag, []).append(val)
    flush()
    return items


def _first(rec, *tags) -> str:
    for t in tags:
        if rec.get(t):
            return rec[t][0]
    return ""


def _to_item(rec: dict, source: str) -> Item | None:
    title = _first(rec, "TI", "T1")
    if not title:
        return None
    doi = _first(rec, "DO").lower() or None
    url = _first(rec, "UR")
    if not doi and "doi.org/" in url:
        doi = url.split("doi.org/", 1)[1].lower()
    published = None
    m = _DATE.search(_first(rec, "DA", "PY", "Y1"))
    if m:
        published = _iso(m.group(1), m.group(2), m.group(3))
    year = m.group(1) if m else ""
    uid = f"doi:{doi}" if doi else \
        f"ris:{source}:{hashlib.sha1((norm(title) + year).encode()).hexdigest()[:12]}"
    authors = rec.get("AU", []) + rec.get("A1", [])
    kws = [k for line in rec.get("KW", []) for k in re.split(r"[;|]", line)]
    return Item(
        uid=uid, source=source, kind="article", title=title,
        abstract=_first(rec, "AB", "N2"), authors="; ".join(authors[:20]),
        journal=_first(rec, "JO", "T2", "JF", "JA"), published=published,
        url=url or (f"https://doi.org/{doi}" if doi else ""), doi=doi,
        keywords=dedupe_keywords(kws), extra={"imported": True},
    )


class ImportsCollector(Collector):
    name = "imports"
    kind = "article"

    def collect(self, since: date, until: date) -> Iterator[Item]:
        root = imports_dir()
        if not root.is_dir():
            return
        for path in sorted(root.rglob("*")):
            if path.suffix.lower() not in (".ris", ".txt") or path.name.lower().startswith("leeme"):
                continue
            rel = path.relative_to(root)
            source = _source_name(rel.parts[0]) if len(rel.parts) > 1 else "imports"
            yield from parse_ris(_read(path), source)
