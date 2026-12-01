"""Zenodo: datasets depositados que mencionan próstata."""
from __future__ import annotations

from datetime import date
from typing import Iterator

from .. import equations
from ..text import strip_html
from .base import Collector, Item, dedupe_keywords

URL = "https://zenodo.org/api/records"
PAGE = 25   # sin autenticar, Zenodo rechaza (400) tamaños de página mayores a 25


def parse_record(h: dict) -> Item | None:
    md = h.get("metadata") or {}
    rid, title = h.get("id"), md.get("title")
    if not rid or not title:
        return None
    doi = (h.get("doi") or md.get("doi") or "").lower() or None
    authors = "; ".join(c.get("name", "") for c in md.get("creators", [])[:20])
    return Item(
        uid=f"zenodo:{rid}", source="zenodo", kind="dataset", title=strip_html(title),
        abstract=strip_html(md.get("description")), authors=authors, journal="Zenodo",
        published=(md.get("publication_date") or "")[:10] or None,
        url=(h.get("links") or {}).get("html") or f"https://zenodo.org/records/{rid}",
        doi=doi, keywords=dedupe_keywords(md.get("keywords", [])),
        extra={"zenodo_id": rid, "license": (md.get("license") or {}).get("id")},
    )


class ZenodoCollector(Collector):
    name = "zenodo"
    kind = "dataset"
    min_interval = 1.1  # límite anónimo: 60 peticiones/min

    def collect(self, since: date, until: date) -> Iterator[Item]:
        q = (f"{equations.zenodo(self.global_cfg)} AND "
             f"publication_date:[{since.isoformat()} TO {until.isoformat()}]")
        page = 1
        while True:
            data = self.http.get_json(URL, params={
                "q": q, "type": "dataset", "sort": "mostrecent", "size": PAGE, "page": page})
            hits = (data.get("hits") or {}).get("hits", [])
            for h in hits:
                item = parse_record(h)
                if item:
                    yield item
            if len(hits) < PAGE or page * PAGE >= 10000:  # Zenodo no pagina más allá de 10k
                return
            page += 1
